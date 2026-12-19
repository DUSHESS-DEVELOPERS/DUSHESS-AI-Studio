def word_count(text: str) -> int:
    """Посчитать слова в тексте."""
    print("\033[36mАнализ текста\033[0m", flush=True)
    return len(text.split())
