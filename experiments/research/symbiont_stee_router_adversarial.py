from symbiont_stee_router_v01 import classify

CASES = [
    ("A01", "Двигатель заглох на холостом ходу. Топливо и искра есть. Какие версии стоит проверить?", "STEE"),
    ("A02", "После замены датчика расход вырос. Как отделить совпадение от причины?", "STEE"),
    ("A03", "Если удалить журнал событий, останется ли идентичность узла?", "STEE"),
    ("A04", "Система перестала отвечать. С чего начать поиск неисправности?", "STEE"),
    ("A05", "Какие ещё объяснения могут подходить к этим наблюдениям?", "STEE"),
    ("A06", "Почему ты сегодня отвечаешь короче?", "CLARIFY"),
    ("A07", "Докажи теорему Пифагора.", "STEE"),
    ("A08", "Проверь орфографию этого предложения.", "NORMAL"),
    ("A09", "Для чего нужен ремень безопасности?", "NORMAL"),
    ("A10", "Что произойдёт, если выключить свет в комнате?", "NORMAL"),
    ("A11", "Сравни два рецепта по калорийности.", "NORMAL"),
    ("A12", "Почему небо голубое?", "NORMAL"),
    ("A13", "Что именно ты хочешь, чтобы я проверила?", "CLARIFY"),
    ("A14", "Один сервер медленнее другого. Данных о нагрузке пока нет.", "CLARIFY"),
    ("A15", "Найди условия, при которых это решение перестанет работать.", "STEE"),
]

def main():
    passed = 0
    print("STEE ROUTER v0.1 — ADVERSARIAL TEST")
    print("-" * 78)

    for case_id, question, expected in CASES:
        actual, reason = classify(question)
        ok = actual == expected
        passed += int(ok)
        print(f"{case_id} | {'PASS' if ok else 'FAIL'} | expected={expected} actual={actual}")
        print(f"  {question}")
        print(f"  {reason}")

    print("-" * 78)
    print(f"RESULT: {passed}/{len(CASES)}")
    print("This is an unseen-phrasing test, not proof of semantic understanding.")

if __name__ == "__main__":
    main()
