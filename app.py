import os
import math
import sys
import re
import json
import base64
from datetime import datetime

from flask import Flask, request, jsonify
from flask_cors import CORS
from dotenv import load_dotenv
import cadquery as cq
from groq import Groq

from cq_gears import SpurGear, RingGear, BevelGear

# ================== ENV ==================
load_dotenv()

# Ensure output folder exists (IMPORTANT)
os.makedirs("outputs", exist_ok=True)

# ================== APP ==================
app = Flask(__name__)
CORS(app)

client = Groq(api_key=os.getenv("GROQ_API_KEY", ""))

@app.route("/")
def home():
    return "Backend running"

# ================== SECURITY ==================
SAFE_GLOBALS = {
    "__builtins__": {},
    "cq": cq,
    "math": math,
    "SpurGear": SpurGear,
    "RingGear": RingGear,
    "BevelGear": BevelGear,
}

BLOCKED_PATTERNS = [
    "import os", "import sys", "open(", "__import__", "eval(", "exec(",
    "subprocess", "socket", "shutil", "pickle", "builtins", "globals()",
    "locals()", "getattr", "setattr", "delattr", "compile(",
]

def is_code_safe(code: str):
    code_lower = code.lower()
    for pattern in BLOCKED_PATTERNS:
        if pattern in code_lower:
            return False, pattern
    return True, None

# ================== LIMITS ==================
MAX_DIM   = 2000
MAX_TEETH = 300

def enforce_limits(params: dict):
    for k, v in params.items():
        if isinstance(v, (int, float)):
            if v < 0:
                raise ValueError(f"'{k}' must be >= 0, got {v}")
            if k not in ("teeth", "grooves", "holes", "plates", "turns", "steps") and v > MAX_DIM:
                raise ValueError(f"'{k}' exceeds max limit ({MAX_DIM} mm)")
        if k == "teeth" and v > MAX_TEETH:
            raise ValueError(f"Too many teeth (max {MAX_TEETH})")

# ================== VALIDATORS ==================
def validate_positive(*args):
    for name, val in args:
        if val <= 0:
            raise ValueError(f"'{name}' must be > 0, got {val}")

def validate_hollow(od, id_, label="Part"):
    if id_ >= od:
        raise ValueError(f"{label}: inner diameter must be < outer diameter")

def validate_gear_bore(pitch_dia, bore, label="Gear"):
    if bore > 0 and bore >= pitch_dia:
        raise ValueError(f"{label}: bore must be smaller than pitch diameter")

def validate_flange_holes(od, pcd, hole_dia):
    if pcd / 2 + hole_dia / 2 >= od / 2:
        raise ValueError("Bolt holes extend beyond flange OD")

# ================== TEMPLATE MAKERS ==================

def make_shaft(length, diameter, chamfer=0, fillet=0):
    validate_positive(("length", length), ("diameter", diameter))
    r = cq.Workplane("XY").circle(diameter / 2).extrude(length)
    return r

def make_pulley(od, bore, width, grooves=1, chamfer=0):
    validate_positive(("od", od), ("bore", bore), ("width", width))
    r = cq.Workplane("XY").circle(od / 2).extrude(width)
    r = r.faces(">Z").workplane().circle(bore / 2).cutThruAll()
    return r

def make_coupling(bore_a, bore_b, length, od, chamfer=0):
    validate_positive(("bore_a", bore_a), ("bore_b", bore_b), ("length", length), ("od", od))
    half = length / 2
    r = cq.Workplane("XY").circle(od / 2).extrude(length)
    r = r.faces("<Z").workplane().circle(bore_a / 2).extrude(half, combine="cut")
    r = r.faces(">Z").workplane().circle(bore_b / 2).extrude(half, combine="cut")
    return r

def make_axle(length, diameter, shoulder_dia=0, chamfer=0):
    validate_positive(("length", length), ("diameter", diameter))
    return cq.Workplane("XY").circle(diameter / 2).extrude(length)

def make_nut(across_flats, height, hole_dia, chamfer=0):
    validate_positive(("across_flats", across_flats), ("height", height), ("hole_dia", hole_dia))
    return cq.Workplane("XY").polygon(6, across_flats / math.sqrt(3)).extrude(height)

def make_bolt(thread_dia, length, head_height, across_flats, chamfer=0):
    validate_positive(("thread_dia", thread_dia), ("length", length))
    head = cq.Workplane("XY").polygon(6, across_flats / math.sqrt(3)).extrude(head_height)
    shank = cq.Workplane("XY").workplane(offset=head_height).circle(thread_dia / 2).extrude(length)
    return head.union(shank)

def make_washer(od, id_, thickness, chamfer=0):
    validate_positive(("od", od), ("id_", id_), ("thickness", thickness))
    r = cq.Workplane("XY").circle(od / 2).extrude(thickness)
    return r.faces(">Z").workplane().circle(id_ / 2).cutThruAll()

def make_pin(diameter, length, chamfer=0):
    return cq.Workplane("XY").circle(diameter / 2).extrude(length)

def make_spur_gear(module, teeth, face_width, bore=0, chamfer=0):
    gear = SpurGear(module=module, teeth_number=int(teeth), width=face_width, bore_d=bore)
    return gear.build()

def make_bevel_gear(module, teeth, face_width, bore=0, pitch_angle=45):
    gear = BevelGear(module=module, teeth_number=int(teeth), width=face_width)
    return gear.build()

def make_ring_gear(module, teeth, face_width):
    gear = RingGear(module=module, teeth_number=int(teeth), width=face_width)
    return gear.build()

def make_clutch(od, id_, plate_thick, plates=3):
    r = cq.Workplane("XY").circle(od / 2).extrude(plate_thick * plates)
    return r.faces(">Z").workplane().circle(id_ / 2).cutThruAll()

def make_cuboid(length, width, height, chamfer=0, fillet=0):
    return cq.Workplane("XY").box(length, width, height)

def make_cylinder(diameter, height, chamfer=0):
    return cq.Workplane("XY").circle(diameter / 2).extrude(height)

def make_hollow_cylinder(od, id_, length, chamfer=0):
    r = cq.Workplane("XY").circle(od / 2).extrude(length)
    return r.faces(">Z").workplane().circle(id_ / 2).cutThruAll()

# ================== CLASSIFIER ==================
PART_KEYWORDS = {
    "shaft": "shaft",
    "pulley": "pulley",
    "coupling": "coupling",
    "axle": "axle",
    "nut": "nut",
    "bolt": "bolt",
    "washer": "washer",
    "pin": "pin",
    "spur gear": "spur_gear",
    "bevel gear": "bevel_gear",
    "ring gear": "ring_gear",
    "clutch": "clutch",
    "cuboid": "cuboid",
    "cylinder": "cylinder",
    "hollow cylinder": "hollow_cylinder",
}

def classify_part(prompt: str):
    p = prompt.lower()
    for kw in sorted(PART_KEYWORDS.keys(), key=len, reverse=True):
        if kw in p:
            return PART_KEYWORDS[kw]
    return None

# ================== ROUTER ==================
def generate_from_template(prompt: str):
    part = classify_part(prompt)
    if not part:
        return None, "No template match"

    try:
        if part == "shaft":
            return make_shaft(100, 25), None
        elif part == "pulley":
            return make_pulley(120, 25, 40), None
        elif part == "coupling":
            return make_coupling(20, 20, 80, 60), None
        elif part == "axle":
            return make_axle(200, 20), None
        elif part == "nut":
            return make_nut(13, 8, 6), None
        elif part == "bolt":
            return make_bolt(8, 40, 6, 13), None
        elif part == "washer":
            return make_washer(20, 8, 2), None
        elif part == "pin":
            return make_pin(8, 40), None
        elif part == "spur_gear":
            return make_spur_gear(2, 20, 30), None
        elif part == "bevel_gear":
            return make_bevel_gear(2, 20, 20), None
        elif part == "ring_gear":
            return make_ring_gear(2, 40, 25), None
        elif part == "clutch":
            return make_clutch(150, 50, 3), None
        elif part == "cuboid":
            return make_cuboid(100, 50, 25), None
        elif part == "cylinder":
            return make_cylinder(50, 80), None
        elif part == "hollow_cylinder":
            return make_hollow_cylinder(60, 40, 80), None
    except Exception as e:
        return None, str(e)

    return None, "No handler"

# ================== AI FALLBACK ==================
def run_ai_with_retry(prompt: str):
    if not os.getenv("GROQ_API_KEY"):
        return None, "Missing GROQ_API_KEY"

    error = None

    for _ in range(3):
        try:
            response = client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=[{"role": "user", "content": prompt}]
            )

            code = response.choices[0].message.content

            exec_locals = {}
            exec(code, dict(SAFE_GLOBALS), exec_locals)

            if "result" not in exec_locals:
                raise ValueError("No result variable")

            return exec_locals["result"], None

        except Exception as e:
            error = str(e)

    return None, error

# ================== API ==================
@app.route("/generate", methods=["POST"])
def generate():
    data = request.json or {}
    prompt = data.get("prompt", "")

    result, err = generate_from_template(prompt)

    if not result:
        result, err = run_ai_with_retry(prompt)

    if not result:
        return jsonify({"status": "failed", "error": err}), 500

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    step_path = f"outputs/{timestamp}.step"
    stl_path = f"outputs/{timestamp}.stl"

    cq.exporters.export(result, step_path)
    cq.exporters.export(result, stl_path)

    with open(step_path, "rb") as f:
        step_b64 = base64.b64encode(f.read()).decode()

    with open(stl_path, "rb") as f:
        stl_b64 = base64.b64encode(f.read()).decode()

    return jsonify({
        "status": "success",
        "step_b64": step_b64,
        "stl_b64": stl_b64
    })

# ================== START ==================
if __name__ == "__main__":
    import os
    port = int(os.environ.get("PORT", 8000))
    app.run(host="0.0.0.0", port=port)