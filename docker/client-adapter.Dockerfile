# Client Adapter — SUMO 차량 하나당 가상 EVACS 클라이언트.
#
# build context = 레포 루트
FROM node:22-slim

# @evacs/client-core 는 github: 의존성이라 git 이 필요하다.
# package-lock.json 이 git+ssh:// 로 고정돼 있어, 컨테이너에 SSH 키 없이
# 받으려면 https 로 바꿔치기해야 한다 (레포는 public).
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && git config --global url."https://github.com/".insteadOf "ssh://git@github.com/"

WORKDIR /app

COPY client-adapter/package.json client-adapter/package-lock.json ./
RUN npm ci

COPY client-adapter/tsconfig.json ./
COPY client-adapter/src ./src
RUN npm run build

ENV EVACS_BRIDGE_URL=ws://python-adapter:8766
CMD ["node", "dist/main.js"]
