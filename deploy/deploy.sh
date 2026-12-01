#!/usr/bin/env bash
# Deploy iParts Store trên server (GitHub Actions gọi qua SSH mỗi lần push main; chạy tay cũng được):
#   bash /home/iparts/app/deploy/deploy.sh
# Chạy lại nhiều lần vẫn an toàn. Toàn bộ nằm trong hàm main(): bash đọc hết script TRƯỚC khi chạy, nên
# "git reset" cập nhật chính file này giữa chừng cũng không làm hỏng lần deploy đang chạy.
set -euo pipefail

main() {
    local app_dir="/home/iparts/app"
    cd "$app_dir"

    echo "==> [1/7] Kiểm tra file .env"
    if [[ ! -f .env ]]; then
        echo "LỖI: thiếu $app_dir/.env – tạo từ .env.example (xem docs/DEPLOY_VM.md)."
        exit 1
    fi
    local debug
    debug="$(grep -E '^DEBUG=' .env | tail -n 1 | cut -d= -f2- | tr -d '\r' | tr '[:upper:]' '[:lower:]')"
    if [[ "$debug" != "false" && "$debug" != "0" ]]; then
        echo "LỖI: .env trên server phải có DEBUG=False (đang là '${debug:-trống}'). Dừng deploy."
        exit 1
    fi

    echo "==> [2/7] Lấy code mới nhất từ origin/main"
    git fetch --quiet origin main
    git reset --hard origin/main
    echo "    Commit: $(git log -1 --format='%h %s')"

    echo "==> [3/7] Cài thư viện Python"
    venv/bin/pip install --quiet --disable-pip-version-check -r requirements.txt

    echo "==> [4/7] Sao lưu DB trước khi migrate"
    bash deploy/backup.sh deploy

    echo "==> [5/7] Migrate"
    venv/bin/python manage.py migrate --noinput

    echo "==> [6/7] Collectstatic"
    venv/bin/python manage.py collectstatic --noinput --verbosity 0

    echo "==> [7/7] Khởi động lại dịch vụ"
    sudo systemctl restart iparts
    sleep 3
    if ! systemctl is-active --quiet iparts; then
        echo "LỖI: dịch vụ iparts không chạy. Xem: sudo journalctl -u iparts -n 50 --no-pager"
        sudo journalctl -u iparts -n 30 --no-pager || true
        exit 1
    fi
    # Gọi thử trang chủ qua socket Gunicorn
    local host code
    host="$(grep -E '^ALLOWED_HOSTS=' .env | tail -n 1 | cut -d= -f2- | tr -d '\r' | cut -d, -f1 | tr -d ' ')"
    code="$(curl -s -o /dev/null -w '%{http_code}' --unix-socket /run/gunicorn/iparts.sock \
            -H "Host: ${host:-localhost}" -H 'X-Forwarded-Proto: https' http://localhost/ || true)"
    echo "    Trang chủ trả về HTTP $code"
    if [[ "$code" != "200" ]]; then
        echo "CẢNH BÁO: trang chủ không trả 200 – kiểm tra log: sudo journalctl -u iparts -n 50 --no-pager"
    fi

    echo "Deploy OK"
}

main "$@"
