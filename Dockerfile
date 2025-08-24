FROM python:3.12-slim
WORKDIR /app

COPY Backend/server/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY Backend/server/ ./
COPY Frontend/client/dist ./client/dist

ENV PORT=5001 HOST=0.0.0.0
EXPOSE 5001
CMD ["python", "app.py"]
