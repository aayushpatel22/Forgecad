import os
import math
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

os.makedirs("outputs", exist_ok=True)

app = Flask(__name__)
CORS(app)

# Groq client (safe init)
client = Groq(api_key=os.getenv("GROQ_API_KEY", ""))

@app.route("/")
def home():
    return "ForgeCAD Backend Running"

# ================== SAFE CAD PRIMITIVES ==================
def make_shaft(length=100, diameter=25):
    return cq.Workplane("XY").circle(diameter / 2).extrude(length)

def make_cylinder(diameter=50, height=80):
    return cq.Workplane("XY").circle(diameter / 2).extrude(height)

def make_cuboid(length=100, width=50, height=25):
    return cq.Workplane("XY").box(length, width, height)

def make_washer(od=30, id=10, thickness=3):
    r = cq.Workplane("XY").circle(od / 2).extrude(thickness)
    return r.faces(">Z").workplane().circle(id / 2).cutThruAll()

def make_gear(module=2, teeth=20, width=10):
    gear = SpurGear(module=module, teeth_number=teeth, width=width)
    return gear.build()

# ================== TEMPLATE ROUTER ==================
def simple_router(prompt: str):
    p = prompt.lower()

    try:
        if "shaft" in p:
            return make_shaft(), None

        if "cylinder" in p:
            return make_cylinder(), None

        if "cube" in p or "cuboid" in p:
            return make_cuboid(), None

        if "washer" in p:
            return make_washer(), None

        if "gear" in p:
            return make_gear(), None

    except Exception as e:
        return None, str(e)

    return None, "No template match"

# ================== SAFE AI GENERATION ==================
def run_ai(prompt: str):
    if not os.getenv("GROQ_API_KEY"):
        return None, "Missing GROQ_API_KEY"

    try:
        response = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a CAD generator using CadQuery.\n"
                        "Return ONLY Python code.\n"
                        "No markdown, no explanation.\n"
                        "You MUST define variable: result\n"
                    )
                },
                {"role": "user", "content": prompt}
            ]
        )

        code = response.choices[0].message.content.strip()

        # HARD CLEAN (removes markdown crash)
        code = code.replace("```python", "").replace("```", "")

        exec_locals = {}

        SAFE_GLOBALS = {
            "__builtins__": {},
            "cq": cq,
            "math": math,
            "SpurGear": SpurGear,
            "RingGear": RingGear,
            "BevelGear": BevelGear,
        }

        exec(code, SAFE_GLOBALS, exec_locals)

        if "result" not in exec_locals:
            return None, "AI did not define 'result'"

        return exec_locals["result"], None

    except Exception as e:
        return None, f"AI execution failed: {str(e)}"

# ================== MAIN API ==================
@app.route("/generate", methods=["POST"])
def generate():
    data = request.json or {}
    prompt = data.get("prompt", "")

    # 1. TEMPLATE FIRST (FAST + SAFE)
    result, err = simple_router(prompt)

    # 2. AI FALLBACK
    if not result:
        result, err = run_ai(prompt)

    # 3. HARD FAIL PROTECTION (NO 500 EVER)
    if result is None:
        return jsonify({
            "status": "failed",
            "error": err
        }), 400

    # ================== EXPORT ==================
    try:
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

    except Exception as e:
        return jsonify({
            "status": "failed",
            "error": f"Export error: {str(e)}"
        }), 500

# ================== START (RAILWAY SAFE) ==================
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    app.run(host="0.0.0.0", port=port)