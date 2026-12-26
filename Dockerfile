FROM python:3.12-slim

# Install ffmpeg so Video-to-Display clips work out of the box
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /studio
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ app/
COPY fonts/ fonts/
RUN mkdir -p /data

ENV STUDIO_DATA=/data
ENV STUDIO_PORT=8770
EXPOSE 8770

CMD ["python", "-m", "app"]
