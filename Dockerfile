FROM python:3.12-slim

WORKDIR /app
COPY trader_harness ./trader_harness
COPY scripts/make_harness_token.py ./scripts/make_harness_token.py

ENV HARNESS_HOST=0.0.0.0 \
    HARNESS_PORT=8090 \
    HARNESS_DATA_DIR=/data \
    HARNESS_MODEL_PROVIDER=mock \
    HARNESS_PAPER_ONLY=true

VOLUME ["/data"]
EXPOSE 8090

CMD ["python", "-m", "trader_harness"]
