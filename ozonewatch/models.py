"""Проверка и загрузка двух конкретных версий предобученных моделей."""

from .paths import MODELS

# Для каждого короткого имени команды храним название репозитория и точную ревизию.
# Так повторное скачивание использует ту же версию файлов с Hugging Face.
MODEL_SPECS = {
    "chronos": ("amazon/chronos-2", "29ec3766d36d6f73f0696f85560a422f50e8498c"),
    "bolt": ("amazon/chronos-bolt-tiny", "a0e552de83495b5c28c14c71c374f3e33280b340"),
}
# config.json описывает модель, model.safetensors содержит обученные веса.
MODEL_FILES = ("config.json", "model.safetensors")


def model_directory(method):
    """Например, для amazon/chronos-2 вернёт models/chronos-2."""
    # Используем только имя модели, а имя владельца репозитория оставляем для загрузки.
    model_id, _ = MODEL_SPECS[method]
    return MODELS / model_id.split("/")[-1]


def missing_model_files(method):
    """Пустой файл тоже считается отсутствующим, например после сбоя загрузки."""
    folder = model_directory(method)
    return [name for name in MODEL_FILES
            if not (folder / name).is_file() or (folder / name).stat().st_size == 0]


def check_models(*, download=False):
    """Проверить файлы на диске и скачать недостающие по явному запросу."""
    statuses = []
    for method, (model_id, revision) in MODEL_SPECS.items():
        missing = missing_model_files(method)
        # Обычная проверка читает только диск. Загрузка запускается с download=True
        # и касается лишь отсутствующих или пустых файлов.
        if missing and download:
            from huggingface_hub import hf_hub_download

            # Ревизия закрепляет версию весов, чтобы повторный запуск был сопоставим.
            for name in missing:
                try:
                    hf_hub_download(model_id, name, revision=revision, local_dir=model_directory(method),
                                    etag_timeout=30)
                except (OSError, RuntimeError) as error:
                    raise RuntimeError(
                        f"Не удалось скачать {name} для {model_id} ({error}). "
                        f"Повторите запуск или сохраните файл вручную в {model_directory(method)}. "
                        "Ссылки приведены в models/README.md."
                    ) from error
            missing = missing_model_files(method)
        # Одинаковая сводка подходит терминалу и ноутбуку. Пустое поле missing означает,
        # что оба файла найдены, а чтение весов произойдёт при запуске модели.
        statuses.append({
            "model": model_id,
            "revision": revision,
            "folder": model_directory(method).name,
            "missing": ", ".join(missing),
        })
    return statuses
