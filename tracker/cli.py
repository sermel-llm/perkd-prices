"""Команды для администрирования: `tracker hash-password`."""

import argparse
import getpass
import secrets
import sys

from tracker.auth import hash_password


def cmd_hash_password() -> int:
    """Спросить пароль (без вывода на экран) и напечатать строку для .env."""
    password = getpass.getpass("Новый пароль: ")
    if len(password) < 10:
        print("Пароль слишком короткий: нужно хотя бы 10 символов.", file=sys.stderr)
        return 1
    if getpass.getpass("Повторите пароль: ") != password:
        print("Пароли не совпадают.", file=sys.stderr)
        return 1
    # В одинарных кавычках: в хэше есть «$», а docker compose и .env-файлы иначе
    # приняли бы «$argon2id» за подстановку переменной
    print(f"TRACKER_PASSWORD_HASH='{hash_password(password)}'")
    return 0


def cmd_secret_key() -> int:
    print("TRACKER_SECRET_KEY=" + secrets.token_urlsafe(48))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="tracker", description="Трекер цен: служебные команды")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("hash-password", help="хэш пароля для TRACKER_PASSWORD_HASH")
    commands.add_parser("secret-key", help="случайный TRACKER_SECRET_KEY")
    args = parser.parse_args()
    return {"hash-password": cmd_hash_password, "secret-key": cmd_secret_key}[args.command]()


if __name__ == "__main__":
    sys.exit(main())
