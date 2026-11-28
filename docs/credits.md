# Чужие материалы в интерфейсе

| Что | Где используется | Источник | Автор | Лицензия |
| --- | --- | --- | --- | --- |
| Схемы двигателей шести типов (`app/web/img/engine-*.jpg`) | главный экран машины и экран «Где искать неисправность» | созданы нейросетью Nano Banana 28.11.2026 | нейросеть по промптам команды, см. ниже | созданы для проекта; внешний вид условный |
| Шрифты Inter и Montserrat | `app/web/fonts` | файлы и тексты лицензий в папке | авторы шрифтов | SIL Open Font License 1.1 |
| Библиотека three.js 0.160.0 (`app/web/vendor/three.module.min.js`, лежит локально, с CDN не грузится) | объёмный вид двигателя на экране «Где искать неисправность», загружается только по кнопке | [three.js](https://github.com/mrdoob/three.js), сборка `build/three.module.min.js` из пакета npm `three@0.160.0` | Three.js Authors | [MIT](https://github.com/mrdoob/three.js/blob/r160/LICENSE), уведомление сохранено в начале файла |

## Схемы двигателей, созданные нейросетью (28.11.2026)

На экране подпись: «Схема создана нейросетью, внешний вид условный». Тип схемы выбирается по модели двигателя машины (`app/web/engine-types.json`, проверка `tests/test_engine_types.py`). Число цилиндров на каждой картинке пересчитано вручную; неверные варианты перегенерированы. Пометки узлов поставлены по координатам и проверены наложением.

| Файл | Тип | Модели | Цилиндры | Модель и способ |
| --- | --- | --- | --- | --- |
| `engine-inline4_petrol.jpg` | рядный 4, бензин (свечи) | ЗМЗ-40904.10, ЗМЗ-40905.10 | 4 | Nano Banana (Gemini image) через инструмент generate_image Antigravity, промпт серии 2 |
| `engine-inline6_diesel.jpg` | рядный 6, дизель (форсунки, ТНВД, турбина) | ЯМЗ-536 (ЯМЗ-534 той же компоновки) | 6 | Nano Banana через generate_image Antigravity, промпт серии 2 |
| `engine-v6_diesel.jpg` | V6, дизель (форсунки, ТНВД в развале) | ЯМЗ-236М2 | 3+3 | Nano Banana через generate_image Antigravity, промпт серии 1 |
| `engine-inline4_diesel.jpg` | рядный 4, дизель (форсунки, ТНВД, турбина) | ЯМЗ-534 | 4 | gemini-nano-banana-2.1 (Vertex, `~/secretary/bin/nanobanana`), без эталона, переведена в серые тона |
| `engine-v8_diesel.jpg` | V8, дизель | ЯМЗ-238 | 4+4 | gemini-nano-banana-2.1 (Vertex, `~/secretary/bin/nanobanana`), без эталона |
| `engine-v8_petrol.jpg` | V8, бензин (свечи и катушки) | ЗМЗ-5234.10 | 4+4 | gemini-nano-banana-2.1 (Vertex, `~/secretary/bin/nanobanana`), без эталона |

Промпты (английский, без текста на картинке):

- Серия 1, общий стиль: Technical cutaway illustration in the style of a clean educational poster: flat light-grey metallic shading, thin dark grey outlines, symmetric and centered, pure white background, absolutely no text, no labels, no numbers, no logos. Side view of the whole engine block cut open lengthwise. Show the camshaft on top with cam lobes, valves with valve springs (two per cylinder), pistons with rings, connecting rods, the crankshaft with counterweights along the bottom, and an oil pan (sump) under the crankcase.
  - V6 дизель: V6 truck diesel engine: exactly six cylinders in two banks of three forming a V at 90 degrees, three-quarter front view so that all six cylinders of both banks are visible, a diesel fuel injector in every cylinder and a high pressure fuel injection pump in the V between the banks with fuel lines to every injector.
- Серия 2, общий стиль: Technical cutaway illustration in the style of a clean educational poster: flat light-grey metallic shading, thin dark grey outlines, pure white background, absolutely no text, no labels, no numbers, no logos. Three-quarter front view from slightly above (the same camera angle for every engine in the series), the whole engine block cut open so every cylinder is visible. Show the camshaft with cam lobes, valves with valve springs, pistons with rings, connecting rods, the crankshaft with counterweights, and an oil pan (sump) at the bottom.
  - рядный 4 бензин: Inline-four petrol engine: exactly four cylinders in one straight row, all four pistons clearly visible, a spark plug in every cylinder.
  - рядный 6 дизель: Inline-six truck diesel engine: exactly six cylinders in one straight row, all six pistons clearly visible, a diesel fuel injector in every cylinder, a high pressure fuel injection pump on the side of the block with thin steel fuel lines to every injector, a turbocharger at the rear.
- рядный 4 дизель: Clean technical cutaway vector illustration, light grey metal, thin dark outlines, pure white background, no text, no labels, no numbers. Three-quarter front view from slightly above, the same camera angle as a series of engine cutaways. An inline-four truck diesel engine cut open so that EXACTLY 4 cylinders in one straight row are visible, count them, every piston fully visible and separated. Valves with springs and a diesel fuel injector on every cylinder, a high pressure fuel injection pump on the side of the block with thin steel fuel lines to all 4 injectors, a turbocharger at the rear, camshaft, connecting rods, crankshaft with counterweights, oil pan at the bottom.
- V8 дизель: Clean technical cutaway vector illustration, light grey metal, thin dark outlines, pure white background, no text, no labels, no numbers. Three-quarter front view from slightly above. A V8 truck diesel engine cut open so that EXACTLY 8 cylinders are visible: two banks forming a V, EXACTLY 4 pistons in the left bank and EXACTLY 4 pistons in the right bank, count them, every piston fully visible and separated. Valves with springs and a diesel fuel injector on every cylinder, a high pressure fuel injection pump in the V with fuel lines to all 8 injectors, connecting rods, crankshaft with counterweights, oil pan at the bottom.
- V8 бензин: Clean technical cutaway vector illustration, light grey metal, thin dark outlines, pure white background, no text, no labels, no numbers. Three-quarter front view from slightly above. A V8 petrol engine cut open so that EXACTLY 8 cylinders are visible: two banks forming a V, EXACTLY 4 pistons in the left bank and EXACTLY 4 pistons in the right bank, count them, every piston fully visible and separated. Valves with springs and a spark plug with an ignition coil on every cylinder, no diesel injectors, connecting rods, crankshaft with counterweights, oil pan at the bottom.

Топливо и компоновка по руководствам (см. `app/diagnostics/compatibility.py`): ЯМЗ — дизели, ЗМЗ-5234.10 и ЗМЗ-409 — бензиновые без турбины. Форсунки и ТНВД отмечаются только у дизеля, свечи и катушки только у бензинового; узел чужого типа называется подписью «не относится к …».
