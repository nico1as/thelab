FROM python:3.13.12-slim-bookworm
WORKDIR /opt/thelab
ENV PYTHONUNBUFFERED=1 UV_NO_CACHE=1
RUN pip install --no-cache-dir uv==0.11.32
COPY pyproject.toml uv.lock ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable
COPY scripts/doctor.py ./scripts/doctor.py
ENV PATH="/opt/thelab/.venv/bin:$PATH"
EXPOSE 8001 8002
CMD ["the-lab", "--host", "0.0.0.0", "--port", "8001"]
