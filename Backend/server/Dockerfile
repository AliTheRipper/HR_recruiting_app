# --- Build frontend ---
FROM node:20-alpine AS client
WORKDIR /client
COPY client/package*.json ./
RUN npm install
COPY client/ ./
RUN npm run build

# --- Build backend ---
FROM python:3.12-slim AS server
WORKDIR /app
COPY server/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY server/ ./

# Copy built frontend into backend image
COPY --from=client /client/dist ./client/dist

# Environment
ENV PORT=5001 HOST=0.0.0.0
EXPOSE 5001

# Start Flask
CMD ["python", "app.py"]