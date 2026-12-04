# Публикация тем и аддонов Omnex

В левом меню Omnex откройте «Маркетплейс» → «Как опубликовать». Там есть подсказки для обоих типов пакетов и готовый JSON. Публикация не требует изменений в Omnex или ручного добавления в реестр.

1. Создайте публичный репозиторий, не форк. В [About → Topics](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/classifying-your-repository-with-topics#adding-topics-to-your-repository) добавьте `omnex-theme` для темы или `omnex-addon` для плагина с текстовыми шаблонами. Это не Git-тег. Используйте один тип на репозиторий.
2. Положите UTF-8 файл `omnex.json` в корень ветки по умолчанию. Размер файла — не более 24 КиБ. Укажите `schema_version`: `2` для темы со стилем, шрифтами, раскладкой или иконками, `1` для палитры или текстовых шаблонов.
3. После индексации GitHub и обновления пятиминутного кеша Omnex репозиторий появится в каталоге. В карточке «Подробнее» Omnex проверит манифест и покажет предпросмотр.

## Пример темы

[Готовый JSON темы «Терминал»](../frontend/src/lib/marketplace-examples/theme-v2.json) — тема v2. [Тема «Сумерки»](../frontend/src/lib/marketplace-examples/theme.json) — тема v1, только палитра. Скопируйте пример в свой `omnex.json`, замените `name` и `description` и оставьте только те блоки, которые хотите поменять.

`base` — `light` или `dark`: от неё наследуются системные цвета и всё, что тема не переопределяет. В v1 `colors` обязателен, в v2 все блоки, кроме `base`, необязательны, но хотя бы один должен быть.

### Цвета — `colors`

Все 11 полей обязательны и принимают только `#RRGGBB`. Цвета `fg` и `muted` должны иметь контраст не менее 4,5:1 с `bg`, `side`, `surface` и `surface2`; `on-accent` — с обоими акцентами.

### Стиль — `style`

| Поле | Значение | По умолчанию |
|---|---|---|
| `radius` | множитель скруглений от `0` (прямые углы) до `2` | `1` |
| `pills` | `false` — главные кнопки и вкладки со скруглением темы вместо «таблеток» | `true` |
| `shadows` | `flat` — без теней (рамки и кольца фокуса остаются) | `default` |
| `density` | `compact`, `default` или `comfortable` — общий шаг отступов | `default` |

### Шрифты — `fonts`

Ключи: `sans` (весь текст), `mono` (код и метки) и `brand` (логотип). У каждого есть `family` (до 6 названий шрифтов, установленных у пользователя, — латиница, цифры, пробел и дефис), `file` (путь к `.woff2` в репозитории, до 2 МиБ) и `weight` (`"400"` или диапазон `"100 900"` для вариативного шрифта). Нужно указать хотя бы `family` или `file`. Если указаны оба, сначала используется файл. Если шрифт не загрузится, браузер возьмёт следующий из списка.

### Раскладка — `layout`

`areas` — от 1 до 4 строк одинаковой длины (до 6 ячеек), как `grid-template-areas` в CSS. Области: `sidebar` — меню с проектами, `main` — чат и страницы, `panel` — панель открытого инструмента, `rail` — кнопки инструментов; `.` — пустая ячейка. Каждая из четырёх областей должна быть на месте, быть прямоугольником и стоять строго с одной стороны от `main`: слева, справа, сверху или снизу, но не по диагонали.

Размеры задаёт Omnex: строки и колонки с `main` растягиваются, остальные — по содержимому. Ширину и высоту областей пользователь меняет перетаскиванием. Области сверху и снизу растягиваются по ширине, и ручка у них меняет высоту. Своя раскладка действует на экранах от 1024 px, а на телефоне и в узком окне остаётся стандартная.

```json
"layout": { "areas": ["sidebar rail", "sidebar panel", "sidebar main"] }
```

### Иконки — `icons`

Путь к SVG-спрайту в репозитории (до 256 КиБ, до 300 иконок). Каждая иконка — `<symbol>` с `id` иконки lucide и `viewBox="0 0 ширина высота"`:

```svg
<svg xmlns="http://www.w3.org/2000/svg">
  <symbol id="send" viewBox="0 0 24 24">
    <path d="M22 2 11 13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
    <path d="M22 2 15 22 11 13 2 9z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" />
  </symbol>
</svg>
```

Внутри `<symbol>` допускаются только фигуры `path`, `circle`, `ellipse`, `line`, `polyline`, `polygon`, `rect` и группы `g`. Цвет — `currentColor`, `none` или `#hex`. Атрибуты оформления можно задать и в `style`. Если у иконки не указаны `fill` и `stroke`, она рисуется как в lucide: контур цветом текста. `<script>`, ссылки, картинки, текст, градиенты, `url(...)`, `DOCTYPE` и сущности не принимаются. Omnex перерисовывает иконки из проверенных фигур, исходный SVG в браузер не попадает. Иконки, которых нет в спрайте, остаются стандартными.

Иконки, которые может заменить тема:

<!-- icons:start -->
`alarm-clock`, `app-window`, `archive`, `archive-arrow-up`, `arrow-down`, `arrow-down-to-line`, `arrow-left`, `arrow-right`, `arrow-up`, `book-open`, `bot`, `brain`, `building-complex`, `check`, `chevron-down`, `chevron-left`, `chevron-right`, `chevron-up`, `chevrons-up-down`, `circle`, `circle-arrow-up`, `circle-check`, `circle-dot`, `clipboard`, `clock`, `cloud-download`, `code-xml`, `container`, `copy`, `download`, `ellipsis`, `external-link`, `eye`, `eye-off`, `file`, `file-code-corner`, `file-image`, `file-pen`, `file-question-mark`, `file-text`, `folder`, `folder-git-2`, `folder-open`, `folder-plus`, `gauge`, `git-branch`, `git-branch-plus`, `git-commit-horizontal`, `globe`, `grip-vertical`, `hand`, `hard-drive`, `house`, `image`, `image-off`, `key-round`, `layers`, `layout-grid`, `list`, `list-checks`, `list-filter`, `list-todo`, `list-tree`, `loader-circle`, `lock`, `log-out`, `maximize-2`, `menu`, `message-square`, `message-square-plus`, `minimize-2`, `minus`, `monitor`, `moon`, `network`, `package`, `palette`, `panel-left`, `panel-right`, `paperclip`, `pencil`, `play`, `plug`, `plus`, `power`, `refresh-cw`, `rotate-cw`, `search`, `send`, `server`, `settings-2`, `shield-check`, `shield-exclamation-point`, `shield-x`, `shrink`, `smartphone`, `sparkles`, `square`, `square-pen`, `star`, `store`, `sun`, `terminal`, `timer`, `trash`, `triangle-exclamation-point`, `undo-2`, `user`, `users`, `users-round`, `wrench`, `x`, `zap`
<!-- icons:end -->

### Установка темы v2

Тема v2 ставится с конкретного коммита, как аддон v2: в «Подробнее» Omnex скачивает и проверяет шрифты и иконки и показывает их в предпросмотре. Файлы хранятся на сервере Omnex по коммиту. Шрифты раздаются по `/api/theme-assets/…` без входа, потому что нужны и на экране входа. Новый коммит в репозитории ставится только вручную, через «Проверить обновления».

## Пример плагина

[Готовый JSON плагина «Шаблоны ревью»](../frontend/src/lib/marketplace-examples/addon.json). Скопируйте его в свой `omnex.json`, замените `name`, `description` и содержимое `actions`.

Плагин добавляет в поле ввода меню «Шаблоны аддонов». Выбор дописывает текст в черновик, не отправляя его. Допускается от одного до восьми шаблонов: до 60 символов в подписи `label` и до 2000 в тексте `text`. Для обоих типов имя ограничено 80 символами, описание — 320. Версия указывается в формате `1.2.3` либо `1.2.3-beta.1`.

## Установка и обновление

Установленный манифест хранится в браузере. Для темы установка и применение — отдельные действия. В разделе «Установлено» можно удалить пакет или вручную проверить и принять обновление. Изменения в GitHub не меняют установленные пакеты автоматически.

Темы и аддоны v1 не выполняют код: это палитры и текстовые шаблоны, установленные в браузере. Темы v2 тоже не выполняют код: это проверенные значения стиля, шрифты WOFF2 и иконки из фигур.

## Аддоны v2

Аддон с `schema_version: 2` устанавливается на сервер Omnex с конкретного коммита и может добавить панель в колонку инструментов, ходить в объявленные API с ключами пользователя и подключить MCP-серверы к Claude и Codex. Код панели выполняется в изолированном iframe без сети и доступа к Omnex; ключи хранятся на сервере и подставляются в запросы только к объявленным адресам. Разрешения показываются до установки, обновления ставятся вручную. Формат и API панели: [ADDONS.md](ADDONS.md).
