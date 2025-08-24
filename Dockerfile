# Using prebuilt Vue dist from Frontend/client/dist
FROM python:3.12-slim

WORKDIR /app

# Install backend deps
COPY Backend/server/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copy backend code
COPY Backend/server/ ./

# Copy prebuilt frontend (so Flask can serve it)
COPY Frontend/client/dist ./client/dist

ENV PORT=5001 HOST=0.0.0.0
EXPOSE 5001

CMD ["python", "app.py"]
