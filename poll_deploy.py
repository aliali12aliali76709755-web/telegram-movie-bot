import urllib.request
import json
import os
import sys
import time

sys.stdout.reconfigure(encoding='utf-8')

API_KEY = os.environ.get("RENDER_API_KEY", "").strip()
SVC_ID = os.environ.get("RENDER_SERVICE_ID", "").strip()
DEPLOY_ID = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("RENDER_DEPLOY_ID", "").strip()

if not API_KEY or not SVC_ID or not DEPLOY_ID:
    raise SystemExit("Set RENDER_API_KEY, RENDER_SERVICE_ID, and pass deploy ID as argv[1].")

url = f"https://api.render.com/v1/services/{SVC_ID}/deploys/{DEPLOY_ID}"
headers = {
    "Authorization": f"Bearer {API_KEY}",
    "Accept": "application/json"
}

for i in range(40):
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
            status = data.get('status')
            print(f"[{i+1}/40] Deploy Status: {status}")
            if status == "live":
                print("Deploy is LIVE on Render!")
                break
            elif status in ["build_failed", "canceled", "deactivated"]:
                print(f"Deploy ended with status: {status}")
                break
    except Exception as e:
        print(f"Check error: {e}")
    time.sleep(10)
