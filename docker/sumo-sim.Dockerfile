# app.py + SUMO 컨테이너 (= run-no-gateway.sh 의 1번 프로세스)
#
# 코드와 시나리오는 이미지에 넣지 않는다 — ../EVACS-Test (레포 SUMO_SIM + 56MB net)를
# compose 에서 볼륨으로 마운트한다. 이 이미지는 SUMO 바이너리 + 파이썬 런타임만 담당.
#
# PPA 를 쓰는 이유: ubuntu universe 의 sumo 는 1.19 대라 app.py 가 쓰는
# traci 1.27 클라이언트와 TraCI 프로토콜 버전이 어긋난다.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

# archive.ubuntu.com 이 국내에서 자주 끊긴다 (.deb 받다가
# "Unable to connect to archive.ubuntu.com:http" 로 빌드 실패).
# 국내 미러로 바꾸고, 그래도 끊길 때를 대비해 재시도/IPv4 고정을 걸어둔다.
# ubuntu:24.04 는 sources.list 가 아니라 deb822 형식의 ubuntu.sources 를 쓴다.
RUN sed -i -e 's|http://archive.ubuntu.com/ubuntu|http://mirror.kakao.com/ubuntu|g' \
           -e 's|http://security.ubuntu.com/ubuntu|http://mirror.kakao.com/ubuntu|g' \
      /etc/apt/sources.list.d/ubuntu.sources \
 && printf 'Acquire::Retries "5";\nAcquire::ForceIPv4 "true";\nAcquire::http::Timeout "30";\n' \
      > /etc/apt/apt.conf.d/99evacs-retries

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      software-properties-common ca-certificates gnupg \
 && add-apt-repository -y ppa:sumo/stable \
 && apt-get update \
 && apt-get install -y --no-install-recommends \
      sumo sumo-tools \
      python3 python3-venv \
      iproute2 \
 && rm -rf /var/lib/apt/lists/*

ENV SUMO_HOME=/usr/share/sumo

# requirements.txt 는 볼륨 안에 있어 빌드 시점에 읽을 수 없으므로 핀을 여기에 둔다.
# traci 는 EVACS-SUMO-Continuous/requirements.txt(>=1.27,<1.28)가 아니라
# **이미지에 깔린 sumo 바이너리 버전에 맞춘다** — TraCI 는 클라이언트/서버 버전이
# 어긋나면 경고 또는 프로토콜 에러를 낸다. ppa:sumo/stable 이 올라가면 같이 올린다.
RUN python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir "Flask>=3.0,<4" "traci==1.28.0"
ENV PATH=/opt/venv/bin:$PATH

# 컨테이너 밖(호스트/다른 컨테이너)에서 지도 UI와 GPS WS 에 붙어야 한다.
# app.py 는 기본값이 127.0.0.1 이라 이 변수를 반드시 준다.
ENV EVACS_BIND_HOST=0.0.0.0 \
    EVACS_NUM_CLIENTS=2 \
    EVACS_TRACI_PORT=8813 \
    PYTHONUNBUFFERED=1

# 작업 디렉터리와 코드는 compose 의 volumes/working_dir 가 붙인다.
WORKDIR /evacs/EVACS-Test/EVACS-SUMO-Continuous
CMD ["python3", "app.py"]
