FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt py-algorand-sdk uvicorn fastapi

COPY . .

ENV PORT=4022
EXPOSE 4022

CMD ["python", "clauseguard_server.py"]
