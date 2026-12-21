#!/bin/bash
# Пульт kazcoins sniper для Mac. Первый запуск сам ставит всё нужное.
cd "$(dirname "$0")" || exit 1

fail() {
  echo; echo "$1"; echo
  read -n 1 -s -r -p "Нажмите любую клавишу, чтобы закрыть"
  exit 1
}
fits() { "$1" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; }

if [ -x .venv/bin/python ] && ! fits .venv/bin/python; then
  fail "В папке .venv старый Python. Удалите папку .venv и запустите этот файл снова."
fi

if [ ! -x .venv/bin/python ]; then
  PY=""
  for v in 3.14 3.13 3.12 3.11; do
    for p in "python$v" "/opt/homebrew/bin/python$v" "/usr/local/bin/python$v" \
             "/Library/Frameworks/Python.framework/Versions/$v/bin/python3"; do
      if command -v "$p" >/dev/null 2>&1 && fits "$p"; then PY="$p"; break 2; fi
    done
  done
  [ -n "$PY" ] || fail "Нужен Python 3.11 или новее. Скачайте его с https://www.python.org/downloads/ и запустите этот файл снова."
  echo "Первый запуск, готовлю программу. Обычно это пара минут."
  "$PY" -m venv .venv || fail "Не получилось создать папку .venv."
fi

# Отметка меняется вместе со списком библиотек, поэтому обновления доедут сами.
WANT="$(cat requirements.txt requirements-pult.txt | shasum | cut -d' ' -f1)"
if [ "$(cat .venv/.pult-installed 2>/dev/null)" != "$WANT" ]; then
  echo "Устанавливаю библиотеки..."
  .venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt -r requirements-pult.txt \
    || fail "Библиотеки не установились. Проверьте интернет и запустите этот файл снова."
  echo "$WANT" > .venv/.pult-installed
fi

echo "Открываю пульт. Это окно не закрывайте, пока он работает."
.venv/bin/python pult.py "$@" || fail "Пульт закрылся с ошибкой. Сделайте снимок этого окна и отправьте автору программы."
