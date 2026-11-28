# SUMO Adapter (python-adapter) — TraCI 로 SUMO 를 읽고 브리지 WS 를 띄운다.
# traci 는 순수 파이썬 클라이언트라 SUMO 바이너리는 필요 없다.
#
# build context = 레포 루트
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app

COPY python-adapter/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY python-adapter/*.py ./

# 브리지는 컨테이너 밖에서 접속해야 하므로 0.0.0.0 에 바인드한다.
ENV EVACS_BRIDGE_HOST=0.0.0.0 \
    EVACS_BRIDGE_PORT=8766 \
    EVACS_TRACI_HOST=sumo-sim \
    EVACS_TRACI_PORT=8813 \
    EVACS_TRACI_ORDER=2

EXPOSE 8766
CMD ["python", "main.py"]
