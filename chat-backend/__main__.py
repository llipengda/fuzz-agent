"""uv run python -m chat_backend --port 8000"""
import argparse
import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description='Local TestSec chat API')
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args()
    uvicorn.run('chat_backend.api:create_app', factory=True, host='127.0.0.1', port=args.port, workers=1, timeout_graceful_shutdown=10)


if __name__ == '__main__':
    main()
