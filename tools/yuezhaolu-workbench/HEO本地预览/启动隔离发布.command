#!/bin/zsh
set -eu
here="${0:A:h}"
bundle="${1:?请提供隔离发布包目录}"
port="${2:?请指定隔离端口}"
[[ "$port" == <3400-3499> ]] || { print -u2 '隔离端口须在 3400–3499'; exit 1; }
candidate="$here/../../../../天命工具/03-专项项目/月昭录博客建设维护/08-工作计划/2026-12-02-广州官网迁移预验收/完整HEO候选"
runtime=$(mktemp -d /private/tmp/yuezhaolu-isolated.XXXXXX)
rsync -a --exclude=.next --exclude=.git --exclude=node_modules --exclude='.env*' --exclude=/public/media --exclude=/public/rss --exclude=/public/llms.txt "$candidate/" "$runtime/"
ln -s "$candidate/node_modules" "$runtime/node_modules"
node "$here/发布包适配.cjs" "$bundle" "$runtime"
cp "$here/黑金排版.css" "$runtime/styles/workbench-article.css"
app="$runtime/pages/_app.js"
[[ -f "$app" ]] || { print -u2 '找不到候选的全局样式入口'; exit 1; }
printf "\nimport '../styles/workbench-article.css'\n" >> "$app"
cp "$here/发布站点地图.js" "$runtime/pages/sitemap.xml.js"
cd "$runtime"
export NEXT_PUBLIC_FONT_AWESOME_PATH=/css/all.min.css
exec node node_modules/next/dist/bin/next dev -H 127.0.0.1 -p "$port"
