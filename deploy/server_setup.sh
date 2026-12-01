#!/usr/bin/env bash
# Cài đặt LẦN ĐẦU cho iParts Store trên Azure VM Ubuntu Server 24.04 (B1s: 1 vCPU, 1 GB RAM).
# Chạy bằng user "iparts" (có sudo):
#   curl -fsSL https://raw.githubusercontent.com/Chinhma/web-linh-kien-iphonee/main/deploy/server_setup.sh -o setup.sh
#   bash setup.sh iparts.example.com
# (hoặc sau khi đã clone: bash /home/iparts/app/deploy/server_setup.sh <DOMAIN>)
# Chạy lại nhiều lần vẫn an toàn. KHÔNG chạy migrate, KHÔNG tạo .env – làm theo hướng dẫn in ra ở cuối.
set -euo pipefail

main() {
    local domain="${1:-}"
    local repo_url="${REPO_URL:-https://github.com/Chinhma/web-linh-kien-iphonee.git}"
    local home_dir="/home/iparts"
    local app_dir="$home_dir/app"
    local data_dir="$home_dir/data"

    if [[ -z "$domain" ]]; then
        echo "Cách dùng: bash server_setup.sh <TÊN_MIỀN>   (vd iparts.koreacentral.cloudapp.azure.com)"
        exit 1
    fi
    if [[ "$(whoami)" != "iparts" ]]; then
        echo "LỖI: hãy chạy bằng user 'iparts' (đang là '$(whoami)')."
        exit 1
    fi

    echo "==> [1/10] Tạo swap 2 GB (RAM chỉ 1 GB)"
    if swapon --show=NAME --noheadings | grep -qx /swapfile; then
        echo "    Swap đã có – bỏ qua."
    else
        sudo fallocate -l 2G /swapfile || sudo dd if=/dev/zero of=/swapfile bs=1M count=2048
        sudo chmod 600 /swapfile
        sudo mkswap /swapfile
        sudo swapon /swapfile
        grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
    fi
    echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-iparts-swap.conf >/dev/null
    sudo sysctl -q -p /etc/sysctl.d/99-iparts-swap.conf

    echo "==> [2/10] Cài gói hệ thống"
    sudo apt-get update -q
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q python3-venv python3-dev build-essential nginx sqlite3 \
        git curl ffmpeg certbot python3-certbot-nginx libjpeg-dev zlib1g-dev ufw

    echo "==> [3/10] Đặt múi giờ Asia/Ho_Chi_Minh"
    sudo timedatectl set-timezone Asia/Ho_Chi_Minh

    echo "==> [4/10] Tạo thư mục dữ liệu $data_dir/{media,backups,logs}"
    mkdir -p "$data_dir/media" "$data_dir/backups" "$data_dir/logs"
    # Nginx (www-data) cần đọc staticfiles / media và kết nối socket Gunicorn -> cho vào nhóm iparts
    sudo usermod -aG iparts www-data
    chmod 750 "$home_dir"
    chmod -R g+rX "$data_dir/media"

    echo "==> [5/10] Lấy code và tạo môi trường ảo Python"
    if [[ -d "$app_dir/.git" ]]; then
        echo "    Đã có $app_dir – cập nhật."
        git -C "$app_dir" fetch --quiet origin main
        git -C "$app_dir" reset --hard origin/main
    else
        git clone "$repo_url" "$app_dir"
    fi
    if [[ ! -x "$app_dir/venv/bin/python" ]]; then
        python3 -m venv "$app_dir/venv"
    fi
    "$app_dir/venv/bin/pip" install --quiet --disable-pip-version-check --upgrade pip wheel
    "$app_dir/venv/bin/pip" install --quiet --disable-pip-version-check -r "$app_dir/requirements.txt"
    chmod +x "$app_dir"/deploy/*.sh

    echo "==> [6/10] Cấu hình systemd (iparts.service) và Nginx cho $domain"
    sudo cp "$app_dir/deploy/gunicorn.service" /etc/systemd/system/iparts.service
    sudo systemctl daemon-reload
    sudo systemctl enable iparts >/dev/null
    sed "s/__DOMAIN__/$domain/g" "$app_dir/deploy/nginx-iparts.conf" | sudo tee /etc/nginx/sites-available/iparts >/dev/null
    sudo ln -sf /etc/nginx/sites-available/iparts /etc/nginx/sites-enabled/iparts
    sudo rm -f /etc/nginx/sites-enabled/default
    sudo nginx -t
    sudo systemctl reload nginx

    echo "==> [7/10] Cho phép 'iparts' restart dịch vụ không cần mật khẩu (chỉ đúng lệnh đó)"
    local sudoers_tmp
    sudoers_tmp="$(mktemp)"
    printf '%s\n' "iparts ALL=(root) NOPASSWD: /usr/bin/systemctl restart iparts, /usr/bin/systemctl restart iparts.service" > "$sudoers_tmp"
    sudo visudo -cf "$sudoers_tmp" >/dev/null
    sudo install -m 0440 -o root -g root "$sudoers_tmp" /etc/sudoers.d/iparts-deploy
    rm -f "$sudoers_tmp"

    echo "==> [8/10] Bật tường lửa ufw (OpenSSH + Nginx Full)"
    sudo ufw allow OpenSSH >/dev/null
    sudo ufw allow 'Nginx Full' >/dev/null
    sudo ufw --force enable >/dev/null
    sudo ufw status | sed 's/^/    /'

    echo "==> [9/10] Cài crontab (hủy đơn quá hạn, tự chuyển trạng thái, sao lưu 3h sáng)"
    crontab "$app_dir/deploy/crontab.txt"

    echo "==> [10/10] Xong phần cài đặt hệ thống."
    cat <<EOF

================================ BƯỚC TIẾP THEO ================================
1. Tạo file cấu hình bí mật (KHÔNG commit):
       cp $app_dir/.env.example $app_dir/.env && nano $app_dir/.env
   Điền tối thiểu: SECRET_KEY, DEBUG=False, ALLOWED_HOSTS=$domain, CSRF_TRUSTED_ORIGINS=https://$domain,
   SITE_URL=https://$domain, SQLITE_PATH=$data_dir/db.sqlite3, MEDIA_ROOT=$data_dir/media, LOG_TO_FILE=False
   cùng các key Gemini/VNPay/MoMo/SePay/Google/email (xem docs/DEPLOY_VM.md).
       chmod 600 $app_dir/.env
2. Đưa dữ liệu lên (tùy chọn – từ máy Windows, đã TẮT runserver):
       scp db.sqlite3 iparts@<IP>:$data_dir/db.sqlite3
       scp -r media/* iparts@<IP>:$data_dir/media/
3. Chạy deploy lần đầu (migrate + collectstatic + khởi động):
       bash $app_dir/deploy/deploy.sh
   Chưa có DB cũ thì tạo admin: cd $app_dir && venv/bin/python manage.py createsuperuser
4. Bật HTTPS (tên miền phải trỏ về IP VM, cổng 80/443 mở trong NSG Azure):
       sudo certbot --nginx -d $domain --redirect -m <email> --agree-tos -n
5. Thêm 3 secrets trên GitHub (Settings > Secrets and variables > Actions):
       VM_HOST=<IP public>, VM_USER=iparts, VM_SSH_KEY=<private key>  (VM_PORT nếu SSH không ở cổng 22)
=================================================================================
EOF
}

main "$@"
