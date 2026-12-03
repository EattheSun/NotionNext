#!/bin/zsh
set -eu
here="${0:A:h}"
if [[ "${1:-}" != "--snapshot" ]]; then
  exec /usr/bin/python3 -B "$here/整站预览监看.py" "$0"
fi
candidate="$here/../../../../天命工具/03-专项项目/月昭录博客建设维护/08-工作计划/2026-12-02-广州官网迁移预验收/完整HEO候选"
run=$(mktemp -d "${TMPDIR:-/private/tmp}/yuezhaolu-preview.XXXXXXXX")
bundle=$(/usr/bin/python3 -B "$here/../生成整站预览.py" "$run/bundles")
app="$run/app"
mkdir "$app"
rsync -a --exclude=.next --exclude=.git --exclude=node_modules --exclude='.env*' --exclude=/public/media --exclude=/public/rss --exclude=/public/llms.txt "$candidate/" "$app/"
ln -s "$candidate/node_modules" "$app/node_modules"
/Users/yuezhao/.local/bin/node "$here/发布包适配.cjs" "$bundle" "$app"
mkdir -p "$app/pages/workbench/[id]"
cp "$here/article-layout.js" "$app/article-layout.js"
cp "$here/文章预览.js" "$app/pages/workbench/[id]/[version].js"
cp "$here/黑金排版.css" "$app/public/workbench-article.css"
cp "$here/发布站点地图.js" "$app/pages/sitemap.xml.js"
printf "\nimport '../styles/workbench-article.css'\n" >> "$app/pages/_app.js"
cd "$app"
export NEXT_PUBLIC_FONT_AWESOME_PATH=/css/all.min.css
exec /Users/yuezhao/.local/bin/node node_modules/next/dist/bin/next dev -H 127.0.0.1 -p 3299
