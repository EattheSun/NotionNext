#!/bin/zsh
cd "${0:A:h}" || exit 1
url=http://127.0.0.1:18763
ready(){
  curl --noproxy '*' --max-time 2 -fsS "$url/api/site-release" >/dev/null 2>&1
}
if ready; then
  open "$url"
  exit
fi
python3 local_server.py &
pid=$!
trap 'kill "$pid" 2>/dev/null' EXIT
for n in {1..30}; do
  if ready; then open "$url"; break; fi
  kill -0 "$pid" 2>/dev/null || { print -u2 "工作台未能启动，请检查本机 18763 端口及服务日志。"; exit 1; }
  sleep 0.2
done
wait "$pid"
