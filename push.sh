#!/usr/bin/env bash
# 用法: ./push.sh <你的PAT>
set -e
TOKEN="${1:?用法: ./push.sh <GitHub PAT>}"
REPO="wdbwdb36-art/junqicnvcs"
git remote set-url origin "https://${TOKEN}@github.com/${REPO}.git"
git branch -M main
git push -u origin main
echo "推送完成：https://github.com/${REPO}"
