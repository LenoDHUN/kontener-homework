import logging
import math
import os
import socket
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from flask import Flask, jsonify, request

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

APP_VERSION = os.environ.get("APP_VERSION", "2.0")
APP_MESSAGE = os.environ.get("APP_MESSAGE", "Hello from Python v2.0!")

app = Flask(__name__)


def compute_primes_for_duration(duration_seconds: float) -> tuple[int, float]:
    """Calculate prime numbers until duration_seconds has elapsed."""
    start = time.perf_counter()
    end_time = start + duration_seconds
    primes_count = 0
    candidate = 2

    while time.perf_counter() < end_time:
        is_prime = True
        limit = math.isqrt(candidate)
        for divisor in range(2, limit + 1):
            if candidate % divisor == 0:
                is_prime = False
                break
        if is_prime:
            primes_count += 1
        candidate += 1

    elapsed = round(time.perf_counter() - start, 2)
    return primes_count, elapsed


@app.route("/api/message", methods=["GET"])
def get_message():
    return jsonify(
        {
            "message": APP_MESSAGE,
            "application": "Kubernetes homework",
        }
    )


@app.route("/api/info", methods=["GET"])
def get_info():
    return jsonify(
        {
            "hostname": socket.gethostname(),
            "version": APP_VERSION,
        }
    )


@app.route("/api/compute", methods=["GET"])
def compute():
    raw_seconds = request.args.get("seconds", default="5")
    try:
        seconds = float(raw_seconds)
    except ValueError:
        seconds = 5.0

    # Clamp between 0.1 and 15 seconds as required
    seconds = max(0.1, min(seconds, 15.0))

    result, execution_time = compute_primes_for_duration(seconds)

    return jsonify(
        {
            "hostname": socket.gethostname(),
            "execution_time": execution_time,
            "calculation": "prime numbers",
            "result": result,
        }
    )


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "healthy"}), 200


def run_server():
    logger.info("Starting Python backend server on port 5000 (version=%s)", APP_VERSION)
    app.run(host="0.0.0.0", port=5000, threaded=True)


def send_compute_request(backend_url: str, compute_duration: float) -> str:
    target = f"{backend_url.rstrip('/')}/api/compute"
    resp = requests.get(
        target,
        params={"seconds": compute_duration},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    return (
        f"HTTP {resp.status_code} from {data.get('hostname')} "
        f"(time={data.get('execution_time')}s, result={data.get('result')})"
    )


def run_load_generator():
    backend_url = os.environ["BACKEND_URL"]
    request_interval = float(os.environ["REQUEST_INTERVAL"])
    compute_duration = float(os.environ["COMPUTE_DURATION"])
    concurrent_requests = int(os.environ["CONCURRENT_REQUESTS"])

    logger.info(
        "Starting load-generator: BACKEND_URL=%s, REQUEST_INTERVAL=%ss, "
        "COMPUTE_DURATION=%ss, CONCURRENT_REQUESTS=%d",
        backend_url,
        request_interval,
        compute_duration,
        concurrent_requests,
    )

    batch_num = 0
    while True:
        batch_num += 1
        logger.info("Starting batch #%d (%d concurrent requests)", batch_num, concurrent_requests)
        with ThreadPoolExecutor(max_workers=concurrent_requests) as executor:
            futures = [
                executor.submit(send_compute_request, backend_url, compute_duration)
                for _ in range(concurrent_requests)
            ]
            for future in as_completed(futures):
                try:
                    outcome = future.result()
                    logger.info("Batch #%d result: %s", batch_num, outcome)
                except Exception as exc:
                    logger.error("Batch #%d request failed: %s", batch_num, exc)

        logger.info("Batch #%d complete. Sleeping %ss...", batch_num, request_interval)
        time.sleep(request_interval)


if __name__ == "__main__":
    mode = os.environ.get("APP_MODE", "server").strip().lower()
    if mode == "server":
        run_server()
    elif mode == "load-generator":
        run_load_generator()
    else:
        raise ValueError(f"Unsupported APP_MODE: '{mode}'. Expected 'server' or 'load-generator'.")
