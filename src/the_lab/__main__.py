import argparse

import uvicorn


def main():
    parser = argparse.ArgumentParser(description="THE LAB — local human/agent workspace")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument("--host", choices=["127.0.0.1", "0.0.0.0"], default="127.0.0.1",
                        help="Use 0.0.0.0 only behind Docker's loopback port publication")
    args = parser.parse_args()
    # Local operator authority. Remote deployment needs authentication first.
    uvicorn.run(
        "the_lab.api:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        timeout_graceful_shutdown=5,
    )


if __name__ == "__main__":
    main()
