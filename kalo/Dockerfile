FROM python:3.13-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

# Mount a persistent disk at /data, or skill history is lost on every deploy.
RUN useradd --create-home kalo && mkdir -p /data && chown kalo /data
USER kalo
ENV KALO_DB=/data/kalo.db KALO_PUBLIC=1 PORT=8090
EXPOSE 8090

# One worker only: running previews and task locks live in this process.
CMD ["sh", "-c", "exec python -m uvicorn app:app --host 0.0.0.0 --port ${PORT} --workers 1"]
