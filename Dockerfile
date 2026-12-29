FROM python:3.11-slim AS model
WORKDIR /build
COPY pyproject.toml ./
COPY src ./src
# The search model becomes part of the image, so the service starts without downloading anything.
RUN pip install --no-cache-dir -e '.[build]' && python -m support.light /model

FROM python:3.11-slim AS app
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir -e . && useradd --create-home app
COPY --from=model /model /model
ENV SEARCH_MODEL_FOLDER=/model
COPY config ./config
COPY shop ./shop
USER app
EXPOSE 8000
# One process on purpose: the background workers run inside it. Caddy is the only one that can reach it, so its address headers are trusted.
CMD ["uvicorn", "support.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]

# The public demo: python -m demo.live. Not for clients.
FROM app AS demo
USER root
RUN pip install --no-cache-dir -e '.[demo]'
COPY sandbox ./sandbox
COPY tests/conversations.json ./tests/conversations.json
COPY demo ./demo
RUN python -m compileall -q src sandbox shop demo && mkdir ready && chown app ready
USER app
# What a slow server would have to compute at every start.
RUN python -m demo.known
ENV PORT=10000
EXPOSE 10000
CMD ["python", "-m", "demo.live"]
