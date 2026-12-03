import sys, socket, importlib

print("Python:", sys.version)

# 1. Зависимости
for mod in ("flask", "requests", "markdown"):
    try:
        importlib.import_module(mod)
        print(f"[OK] {mod} установлен")
    except ImportError:
        print(f"[НЕТ] {mod} не установлен -> выполни: {sys.executable} -m pip install {mod}")

# 2. Порт занят?
s = socket.socket()
try:
    s.bind(("127.0.0.1", 8000))
    print("[OK] Порт 8000 свободен")
except OSError:
    print("[ВНИМАНИЕ] Порт 8000 уже занят (возможно, TyrtamAI уже запущен в другом окне!)")
finally:
    s.close()

# 3. Сервер вообще поднимается?
try:
    from app.server import app
    print("[OK] Код TyrtamAI загружается без ошибок")
except Exception as e:
    print("[ОШИБКА] Не удалось загрузить сервер:", e)

input("\nГотово. Нажми Enter чтобы закрыть...")
