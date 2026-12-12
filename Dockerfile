# Opcional: o MiroFish Standalone não precisa de Docker, mas pode correr num contentor.
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY mirofish ./mirofish
ENV MIROFISH_HOME=/data MIROFISH_HOST=0.0.0.0 MIROFISH_NO_BROWSER=1
VOLUME ["/data"]
EXPOSE 5001
CMD ["python", "-m", "mirofish", "serve", "--host", "0.0.0.0", "--port", "5001", "--no-browser"]
