"""Worker for the PaddleOCR-VL layout pipeline. Runs in .venv-paddle (paddleocr + paddlepaddle), NOT the main venv.

Protocol: one JSON object per stdin line {"png": path}; one JSON line per reply on the ORIGINAL stdout
({"blocks": [{"label","bbox","content"}...]} or {"error": ...}). Library chatter goes to stderr.
Layout detection (PP-DocLayoutV3) runs here on CPU; every recognized crop is sent to the vLLM server,
whose URL must be loopback (the SSH tunnel) and whose key comes from VLLM_API_KEY.
"""
import json
import os
import sys
from urllib.parse import urlparse

proto = sys.stdout
sys.stdout = sys.stderr
os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")


def main():
    url, model = sys.argv[1], sys.argv[2]
    if (urlparse(url).hostname or "") not in ("127.0.0.1", "localhost", "::1"):
        sys.exit("worker refuses non-loopback server URL")
    from paddleocr import PaddleOCRVL
    pipe = PaddleOCRVL(pipeline_version="v1.6", vl_rec_backend="vllm-server", vl_rec_server_url=url,
                       vl_rec_api_model_name=model, vl_rec_api_key=os.environ.get("VLLM_API_KEY"),
                       use_doc_orientation_classify=False, use_doc_unwarping=False,
                       use_chart_recognition=False, use_seal_recognition=False)
    proto.write(json.dumps({"ready": True}) + "\n")
    proto.flush()
    for line in sys.stdin:
        try:
            req = json.loads(line)
            res = list(pipe.predict(req["png"]))[0]
            j = res.json
            d = j.get("res", j)
            blocks = [{"label": b["block_label"], "bbox": b["block_bbox"], "content": b["block_content"]}
                      for b in d["parsing_res_list"]]
            out = {"blocks": blocks}
        except Exception as e:  # noqa: BLE001
            out = {"error": f"{type(e).__name__}: {e}"[:500]}
        proto.write(json.dumps(out) + "\n")
        proto.flush()


if __name__ == "__main__":
    main()
