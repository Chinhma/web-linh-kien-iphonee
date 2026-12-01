#!/usr/bin/env bash
# Sao lưu DB SQLite an toàn khi web đang chạy (lệnh .backup của sqlite3, đúng cả khi bật WAL).
# Dùng: bash deploy/backup.sh [nhãn]      – cron chạy lúc 3h sáng; deploy.sh gọi trước mỗi lần migrate.
# Giữ 14 bản mới nhất trong /home/iparts/data/backups/.
set -euo pipefail

main() {
    local app_dir="/home/iparts/app"
    local backup_dir="/home/iparts/data/backups"
    local keep=14
    local label="${1:-daily}"

    # Đọc SQLITE_PATH từ .env (không "source" cả file vì có giá trị chứa khoảng trắng / ký tự đặc biệt)
    local db_path=""
    if [[ -f "$app_dir/.env" ]]; then
        db_path="$(grep -E '^SQLITE_PATH=' "$app_dir/.env" | tail -n 1 | cut -d= -f2- | tr -d '\r' | sed -e 's/^["'\'']//' -e 's/["'\'']$//')"
    fi
    db_path="${db_path:-$app_dir/db.sqlite3}"

    if [[ ! -f "$db_path" ]]; then
        echo "[backup] Chưa có DB ở $db_path – bỏ qua."
        return 0
    fi

    mkdir -p "$backup_dir"
    local target="$backup_dir/db-$(date +%F-%H%M)-${label}.sqlite3"
    sqlite3 "$db_path" ".backup '$target'"
    sqlite3 "$target" "PRAGMA integrity_check;" | grep -qx "ok" || { echo "[backup] LỖI: bản sao $target hỏng!"; exit 1; }
    echo "[backup] Đã sao lưu $(du -h "$target" | cut -f1) -> $target"

    # Giữ $keep bản mới nhất
    ls -1t "$backup_dir"/db-*.sqlite3 2>/dev/null | tail -n +"$((keep + 1))" | xargs -r rm -f --
    echo "[backup] Hiện có $(ls -1 "$backup_dir"/db-*.sqlite3 | wc -l) bản sao lưu."
}

main "$@"
