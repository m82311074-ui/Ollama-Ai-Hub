# Ollama AI Hub

Tamamen yerel çalışan, terminal tabanlı (TUI) bir Multi-Agent AI uygulaması.
Sadece Python standart kütüphanesi kullanır — **harici bağımlılık yoktur**.

## Gereksinimler

- Python 3.10+
- Çalışan Ollama (`http://localhost:11434`)
- Aşağıdaki modeller (ya da benzer isimli karşılıkları):
  - `qwen2.5-coder:7b`
  - `qwen3-coder:30b`
  - `phi4-mini:latest`

## Chat komutları

Mesaj yazarken satırın başında `/` kullanın. `/` ile başlamayan **her şey**
modele normal mesaj olarak gider — yani "selam", "merhaba", "model nedir"
gibi kelimeler artık serbestçe yazılabilir.

| Komut | Etki |
|-------|------|
| `/m`  | Model seçiciyi aç |
| `/c`  | Sohbeti temizle |
| `/q`  | Ana menüye dön |
| `/h`  | Komut listesini göster |
| `//`  | Satır başındaki literal `/` kaçışı |

## Çalıştırma

```bash
cd ollama-ai-hub
python main.py