import os
import math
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

os.makedirs("outputs", exist_ok=True)

# ================== APP ==================
app = Flask(__name__)
CORS(app)

client = Groq(api_key=os.getenv("GROQ_API_KEY", ""))

@app.route("/")
def home():
    return "Backend running"

# ================== SAFE GLOBALS ==================
SAFE_GLOBALS = {
    "__builtins__": {},
    "cq": cq,
    "math": math,
    "SpurGear": SpurGear,
    "RingGear": RingGear,
    "BevelGear": BevelGear,
}

# ================== CAD SHAPES ==================
def make_shaft(length, diameter):
    return cq.Workplane("XY").circle(diameter / 2).extrude(length)

def make_cylinder(diameter, height):
    return cq.Workplane("XY").circle(diameter / 2).extrude(height)

def make_cuboid(length, width, height):
    return cq.Workplane("XY").box(length, width, height)

# ================== TEMPLATE ROUTER ==================
def simple_router(prompt: str):
    p = prompt.lower()

    if "shaft" in p:
        return make_shaft(100, 25), None
    if "cylinder" in p:
        return make_cylinder(50, 80), None
    if "cube" in p or "cuboid" in p:
        return make_cuboid(100, 50, 25), None

    return None, "No template match"

# ================== AI GENERATION (SAFE) ==================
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
                        "You are a CAD Python generator using CadQuery.\n"
                        "Return ONLY valid Python code.\n"
                        "No explanations, no markdown, no text.\n"
                        "You MUST define a variable called 'result'."
                    )
                },
                {
                    "role": "user",
                    "content": prompt
                }
            ]
        )

        code = response.choices[0].message.content.strip()
        print("AI OUTPUT:\n", code)

        if "result" not in code:
            return None, "AI did not return valid CAD code"

        exec_locals = {}

        try:
            exec(code, dict(SAFE_GLOBALS), exec_locals)
        except Exception as e:
            return None, f"Exec error: {str(e)}"

        if "result" not in exec_locals:
            return None, "No result generated"

        return exec_locals["result"], None

    except Exception as e:
        return None, str(e)

# ================== API ==================
@app.route("/generate", methods=["POST"])
def generate():
    data = request.json or {}
    prompt = data.get("prompt", "")

    # 1. Try templates first
    result, err = simple_router(prompt)

    # 2. If failed → AI fallback
    if not result:
        result, err = run_ai(prompt)

    if not result:
        return jsonify({
            "status": "failed",
            "error": err
        }), 500

    # ================== EXPORT ==================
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
    port = int(os.environ.get("PORT", 8000))
    app.run(host="0.0.0.0", port=port)