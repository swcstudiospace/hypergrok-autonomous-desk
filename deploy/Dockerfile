FROM python:3.12-slim
RUN pip install --no-cache-dir "hyperliquid-python-sdk>=0.24,<1"
WORKDIR /workspace/hypergrok
COPY . /workspace/hypergrok
ENV HYPERLIQUID_NETWORK=testnet
VOLUME ["/workspace/trading-desk"]
ENTRYPOINT ["python3", "/workspace/hypergrok/scripts/strategy_engine.py", "--desk-root", "/workspace/trading-desk"]
CMD ["--loop", "--interval", "60"]
