FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TGJ_DATA_DIR=/data TGJ_HOST=0.0.0.0 TGJ_NO_BROWSER=1 TGJ_MODE=accounts
RUN useradd -m -u 10001 tgj && mkdir /data && chown tgj /data
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY static static
COPY run.py manage.py ./
USER tgj
VOLUME /data
EXPOSE 5000
CMD ["python", "run.py", "--server"]
