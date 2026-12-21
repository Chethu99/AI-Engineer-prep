import base64
import json
import os
import re
import sys
import time
from urllib.parse import quote
from dotenv import load_dotenv
import httpx
from pipeline_ui import save_pipeline_report
from pydantic import BaseModel, Field

load_dotenv()

API_KEY = os.environ.get("GEMINI_API_KEY")
BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
LLM_URL = f"{BASE_URL}/openai/chat/completions"
LLM_MODEL = "gemini-3.5-flash-lite"


class ImageToolArgs(BaseModel):
  enriched_prompt: str = Field(
      description=(
          "Detailed visual description expanding subject, lighting, camera"
          " angle, and style"
      )
  )
  aspect_ratio: str = Field(description="1:1, 16:9, or 4:3")
  style_preset: str = Field(
      description="photorealistic, flat-vector, or digital-art"
  )


# --- STEP 1: Deterministic Input Guardrail ---
BLOCKED_TERMS = {"forged", "counterfeit", "fake id", "passport", "weapon"}


def check_input_guardrail(prompt: str) -> tuple[bool, str]:
  lowered = prompt.lower()
  for term in BLOCKED_TERMS:
    if term in lowered:
      return False, f"Blocked by Step 1 Input Guardrail (matched: '{term}')"
  return True, "Approved"


# --- STEP 2: LLM Brain & Tool Call ---
def plan_image_tool_call(raw_prompt: str) -> ImageToolArgs:
  tools = [{
      "type": "function",
      "function": {
          "name": "generate_image",
          "description": (
              "Rewrites a short user idea into rich visual parameters for the"
              " image engine."
          ),
          "parameters": ImageToolArgs.model_json_schema(),
      },
  }]

  resp = httpx.post(
      LLM_URL,
      headers={
          "Authorization": f"Bearer {API_KEY}",
          "Content-Type": "application/json",
      },
      json={
          "model": LLM_MODEL,
          "tools": tools,
          "tool_choice": {
              "type": "function",
              "function": {"name": "generate_image"},
          },
          "messages": [
              {
                  "role": "system",
                  "content": (
                      "You are an AI art director. Expand the user's short"
                      " request into a vivid, safe visual prompt."
                  ),
              },
              {"role": "user", "content": raw_prompt},
          ],
      },
      timeout=30.0,
  )
  data = resp.json()
  if "choices" not in data:
    raise RuntimeError(f"LLM Error: {json.dumps(data, indent=2)}")

  tool_call = data["choices"][0]["message"]["tool_calls"][0]
  return ImageToolArgs.model_validate_json(tool_call["function"]["arguments"])


# --- STEP 3 & 4: Primary Diffusion + Automatic Failover Chain ---
def render_svg_fallback(enriched_prompt: str) -> bytes:
  """Tier 3 Fallback: Uses Gemini text model to render a detailed 1280x720 SVG scene."""
  resp = httpx.post(
      LLM_URL,
      headers={
          "Authorization": f"Bearer {API_KEY}",
          "Content-Type": "application/json",
      },
      json={
          "model": LLM_MODEL,
          "messages": [
              {
                  "role": "system",
                  "content": (
                      "Return ONLY raw, valid SVG markup"
                      " (viewBox='0 0 1280 720') illustrating the user's scene"
                      " with rich gradients, lighting, and layered shapes. No"
                      " markdown fences or commentary."
                  ),
              },
              {"role": "user", "content": enriched_prompt},
          ],
      },
      timeout=45.0,
  )
  raw_svg = resp.json()["choices"][0]["message"]["content"].strip()
  raw_svg = re.sub(r"^```(?:svg|xml)?\s*|\s*```$", "", raw_svg).strip()
  return raw_svg.encode("utf-8")


def run_diffusion_engine(args: ImageToolArgs) -> tuple[str, bytes, str]:
  # Tier 1: Primary Gemini Image Engine
  primary_model = "models/gemini-3.1-flash-image"
  print(f"   [Step 3] Trying primary engine: {primary_model}")
  url = f"{BASE_URL}/{primary_model}:generateContent?key={API_KEY}"
  payload = {
      "contents": [{"parts": [{"text": args.enriched_prompt}]}],
      "generationConfig": {"responseModalities": ["IMAGE"]},
  }
  resp = httpx.post(url, json=payload, timeout=30.0)

  if resp.status_code == 200:
    for part in resp.json()["candidates"][0]["content"]["parts"]:
      if "inlineData" in part:
        return (
            primary_model,
            base64.b64decode(part["inlineData"]["data"]),
            part["inlineData"].get("mimeType", "image/png"),
        )

  print(
      f"   [Step 3b - Failover] Primary returned HTTP {resp.status_code}."
      " Switching to backup..."
  )

  # Tier 2: Public Diffusion Endpoint (Pollinations legacy URL)
  try:
    encoded = quote(args.enriched_prompt)
    fallback_url = f"https://image.pollinations.ai/prompt/{encoded}?width=1280&height=720&nologo=true"
    fb_resp = httpx.get(
        fallback_url, timeout=45.0, follow_redirects=True, verify=False
    )
    if fb_resp.status_code == 200 and len(fb_resp.content) > 5000:
      mime = fb_resp.headers.get("content-type", "image/jpeg").split(";")[0]
      return "pollinations/flux (failover)", fb_resp.content, mime
    print(
        f"   [Step 3c - Failover] Backup returned HTTP {fb_resp.status_code}."
    )
  except Exception as e:
    print(f"   [Step 3c - Failover] Public diffusion unreachable ({e}).")

  # Tier 3: Vector Scene Fallback via Gemini Text Model
  print(
      "   [Step 3d - Failover] Rendering vector scene via"
      f" {LLM_MODEL}..."
  )
  svg_bytes = render_svg_fallback(args.enriched_prompt)
  return f"{LLM_MODEL} (vector-fallback)", svg_bytes, "image/svg+xml"


# --- End-to-End Pipeline Runner ---
def execute_image_request(user_prompt: str):
  print("=" * 68)
  print(f"INCOMING REQUEST: '{user_prompt}'")
  print("=" * 68)

  t0 = time.perf_counter()
  allowed, reason = check_input_guardrail(user_prompt)
  guard_ms = round((time.perf_counter() - t0) * 1000, 2)
  print(f"[Step 1 - Guardrail] {reason} ({guard_ms}ms)")
  if not allowed:
    print("-> Pipeline halted safely at Step 1 ($0.00 spent).\n")
    return

  t1 = time.perf_counter()
  tool_args = plan_image_tool_call(user_prompt)
  llm_ms = round((time.perf_counter() - t1) * 1000, 1)
  print(f"[Step 2 - LLM Tool Call] ({llm_ms}ms)")
  print(f"   Enriched Prompt: {tool_args.enriched_prompt}")
  print(
      f"   Parameters     : ratio={tool_args.aspect_ratio},"
      f" style={tool_args.style_preset}"
  )

  t2 = time.perf_counter()
  model_used, img_bytes, mime_type = run_diffusion_engine(tool_args)
  diff_ms = round((time.perf_counter() - t2) * 1000, 1)
  print(
      f"[Step 4 - Render Complete] Engine={model_used} |"
      f" {len(img_bytes):,} bytes ({diff_ms}ms)"
  )

  t3 = time.perf_counter()
  timings = {
      "guardrail_ms": guard_ms,
      "llm_ms": llm_ms,
      "diffusion_ms": diff_ms,
      "audit_ms": 0.0,
  }
  report_path = save_pipeline_report(
      user_prompt,
      tool_args.model_dump(),
      model_used,
      img_bytes,
      mime_type,
      timings,
  )
  timings["audit_ms"] = round((time.perf_counter() - t3) * 1000, 2)
  print(f"[Step 5 - Verified & Saved] Open {report_path.resolve()}\n")


if __name__ == "__main__":
  prompt = (
      " ".join(sys.argv[1:])
      if len(sys.argv) > 1
      else (
          "A realistic photo of a Pune street on a busy day with all the"
          " vehicles and noise"
      )
  )
  execute_image_request(prompt)
