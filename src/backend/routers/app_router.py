import os
import json
import time

from fastapi import APIRouter
from config import STATIC_DIR

app_router = APIRouter()

# TODO: Add build info back in
# @app_router.get("/build-info")
# async def get_build_info():
#     """
#     Return the current build information from the static assets
#     """
#     try:
#         # Read the build-info.json file that will be generated during build
#         build_info_path = os.path.join(STATIC_DIR, "build-info.json")
#         with open(build_info_path, 'r') as f:
#             build_info = json.load(f)
#         return build_info
#     except Exception as e:
#         # Return a default response if file doesn't exist
#         print(f"Error reading build-info.json: {str(e)}")
#         return {"buildHash": "development", "timestamp": int(time.time())}

@app_router.get("/config")
async def get_app_config():
    """
    Return runtime configuration for the frontend
    """
    demo_mode = os.getenv("ALCOVE_DEMO_MODE", "false") == "true"
    return {
        "coderUrl": os.getenv("CODER_URL", ""),
        # Same condition as dependencies.get_optional_coder_api: the
        # frontend gates /api/workspace/state on this so instances without
        # Coder never fire a request that can only answer 503. Boolean
        # only; the key itself never leaves the server.
        "coderEnabled": bool(os.getenv("CODER_URL") and os.getenv("CODER_API_KEY")),
        # A browser-side localhost URL targets each visitor's own machine. Do
        # not silently enable a local shell in the public deployment.
        "ttydUrl": os.getenv("TTYD_URL", ""),
        "posthogKey": os.getenv("VITE_PUBLIC_POSTHOG_KEY", ""),
        "posthogHost": os.getenv("VITE_PUBLIC_POSTHOG_HOST", ""),
        "devMode": os.getenv("PAD_DEV_MODE", "false") == "true",
        "demoMode": demo_mode,
        # The public demo stack runs no Ollama on purpose (anonymous AI
        # generation is a compute-abuse magnet and read-only mode blocks
        # generation anyway; OLLAMA_URL points at the discard port). The
        # frontend gates its /api/ai/ollama/api/tags polling on this flag
        # so demo visitors never generate a stream of 503s against an
        # upstream that is absent by design. Outside demo mode a 503 from
        # the proxy is a real signal (operator Ollama down), so polling
        # stays on.
        "ollamaEnabled": not demo_mode,
        "registrationContactEmail": os.getenv("REGISTRATION_CONTACT_EMAIL", ""),
    }
