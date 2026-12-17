# NPA · Nonlinear Pressure Advance для Klipper

[English](docs/english.md) · [Быстрый старт](#быстрый-старт) · [Управление](#управление) · [Калибровка](#калибровка) · [Расчёт подачи](docs/model.md) · [Эксперимент](docs/experiment.md)

NPA меняет опережение экструдера в зависимости от объёмного расхода. При разгоне плагин заранее подаёт часть пластика, при торможении отводит пруток. После компенсации плагин не ограничивает скорость и ускорение экструдера.

## Быстрый старт

**На хосте Klipper**

~~~sh
git clone https://github.com/ariloulaleelay/klipper-npa.git
cd klipper-npa
python3 install.py
~~~

Установщик собирает плагин для `~/klipper` и настраивает `~/printer_data/config/printer.cfg`. Перед изменением файла он сохраняет резервную копию. Для других путей см. [ручную установку](#ручная-установка).

После сообщения `NPA installed` перезапустите Klipper.

~~~sh
sudo systemctl restart klipper
~~~

В консоли принтера выполните `SET_NONLINEAR_PA`. Ответ `model=log enabled=0` означает, что плагин загружен и работает штатный PA.

## Управление

Чтобы включить NPA, добавьте в стартовый G-код команду со [своим значением `ALPHA`](#калибровка).

~~~gcode
SET_NONLINEAR_PA ALPHA=0.50
~~~

| Параметр | Описание | По умолчанию |
|---|---|---|
| `ALPHA` | Коэффициент компенсации, мм³. `ALPHA=0` возвращает штатный PA. | `0` при запуске |
| `Q_MIN` | Порог расхода, ниже которого коэффициент PA постоянен. | `1` мм³/с, если `q_min` не задан |
| `SMOOTH_TIME` | Ширина окна сглаживания, 0 < T ≤ 0,2 с. | `smooth_time` из конфигурации. При установке — `0.040` с |

## Калибровка

Для подбора `ALPHA` используйте [башню из инструкции Klipper](https://www.klipper3d.org/Pressure_Advance.html). Перед первым слоем вставьте в G-код одну из команд.

**Direct Drive** · 0–0,60 мм³

~~~gcode
TUNING_TOWER COMMAND=SET_NONLINEAR_PA PARAMETER=ALPHA START=0 FACTOR=0.012
~~~

**Длинный Bowden** · пробный диапазон 0–1,50 мм³

~~~gcode
TUNING_TOWER COMMAND=SET_NONLINEAR_PA PARAMETER=ALPHA START=0 FACTOR=0.030
~~~

Измерьте штангенциркулем высоту от основания башни до участка с самыми ровными углами. Умножьте высоту в миллиметрах на `FACTOR`.

Например, для Direct Drive на высоте 25 мм получаем `ALPHA = 25 × 0.012 = 0.30`.

Выполните `RESTART` в консоли принтера. В стартовом G-коде замените `TUNING_TOWER` на [команду с выбранным `ALPHA`](#управление).

## Ручная установка

### Сборка и копирование

Понадобятся Python 3 и компилятор C с поддержкой GNU C11. Клонируйте репозиторий или распакуйте архив из **Code → Download ZIP**. Перейдите в каталог с `LICENSE` и `nonlinear_pa`.

Укажите в `K` каталог `klippy` вашей установки. Команды соберут библиотеку на хосте и скопируют плагин в `klippy/extras/nonlinear_pa`.

~~~sh
K="$HOME/klipper/klippy"
P="$K/extras/nonlinear_pa"
python3 nonlinear_pa/build.py --klippy "$K" &&
  mkdir "$P" &&
  cp LICENSE nonlinear_pa/{__init__.py,build.py,nonlinear_pa.c,nonlinear_pa.so} "$P/"
~~~

Если каталог плагина уже есть, `mkdir` остановит копирование. При ошибке `Check nonlinear_pa ABI` проверьте путь `K` и совместимость заголовков Klipper.

### Конфигурация

Добавьте в `printer.cfg` одну секцию. Значение `smooth_time` обязательно. В примере задано окно 40 мс.

~~~ini
[nonlinear_pa]
extruder: extruder
q_min: 1.0
smooth_time: 0.040
~~~

Перезапустите службу Klipper и проверьте статус командой `SET_NONLINEAR_PA` в консоли принтера.

## Удаление

Уберите команды NPA из G-кода, а из `printer.cfg` удалите секцию `[nonlinear_pa]` и связанные с плагином макросы и подключения. Перезапустите Klipper и удалите каталог `klippy/extras/nonlinear_pa`.

## Разработка

[Методика измерений](docs/measurements.md)

Тесты запускаются из корня проекта в отдельном окружении. Для сравнения с эталонной кинематикой укажите корень совместимой копии Klipper. Проверки компилируют временные библиотеки и не подключаются к принтеру.

~~~sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install numpy scipy
KLIPPER_DIR="$HOME/klipper" python -m unittest discover -s tests -v
~~~

Для проверки одной калибровки достаточно `python3 -m unittest discover -s tests -p test_calibrate.py`. Чтобы перестроить иллюстрации, установите `matplotlib` и запустите `python3 -m examples.plot`.
