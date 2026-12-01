(() => {
  const editor = document.querySelector('#semantic-annotation-form');
  if (!editor) return;
  const metadata = JSON.parse(document.querySelector('#semantic-fact-metadata').textContent);
  const list = editor.querySelector('[data-fact-list]');
  const total = editor.querySelector('[name="facts-TOTAL_FORMS"]');
  const add = editor.querySelector('[data-add-fact]');
  const source = document.querySelector('#annotation-source');
  const status = editor.querySelector('[data-editor-status]');
  let selectedQuote = '';
  document.addEventListener('selectionchange', () => {
    const selection = window.getSelection();
    if (selection && source.contains(selection.anchorNode) && source.contains(selection.focusNode) && selection.toString().trim()) {
      selectedQuote = selection.toString();
    }
  });
  const field = (row, name) => row.querySelector(`[name$="-${name}"]`);
  function update(row, changedCode = false) {
    const spec = metadata[field(row, 'code').value];
    const kind = spec?.kind || 'text';
    const modeInput = field(row, 'value_mode');
    for (const option of modeInput.options) option.disabled = kind !== 'number' && !['exact', 'unknown'].includes(option.value);
    if (kind !== 'number' && !['exact', 'unknown'].includes(modeInput.value)) modeInput.value = 'exact';
    const mode = modeInput.value;
    const show = (selector, visible) => { row.querySelector(selector).hidden = !visible; };
    show('[data-boolean]', kind === 'boolean');
    show('[data-value-mode]', kind !== 'boolean');
    show('[data-scalar]', kind !== 'boolean' && mode === 'exact');
    show('[data-minimum]', kind === 'number' && ['range', 'at_least', 'approximate'].includes(mode));
    show('[data-maximum]', kind === 'number' && ['range', 'at_most'].includes(mode));
    show('[data-unit]', kind === 'number');
    show('[data-payment]', !!spec?.payment);
    show('[data-services]', field(row, 'code').value === 'combined_payment');
    field(row, 'value_text').inputMode = kind === 'number' ? 'decimal' : 'text';
    field(row, 'minimum').inputMode = 'decimal';
    field(row, 'maximum').inputMode = 'decimal';
    if (changedCode) {
      field(row, 'unit').value = spec?.unit || '';
      field(row, 'value_mode').value = 'exact';
      if (field(row, 'code').value === 'business_opinion') field(row, 'state').value = 'opinion';
      if (field(row, 'code').value === 'building_floors') field(row, 'scope').value = 'building';
      // Changing a characteristic must not carry a previously entered value into another fact.
      for (const name of ['value_text', 'minimum', 'maximum', 'value_bool']) field(row, name).value = '';
      update(row);
    }
  }
  function count() {
    const rows = [...list.querySelectorAll('[data-fact-row]')].filter(row => !field(row, 'DELETE').checked);
    rows.forEach((row, i) => { row.querySelector('[data-fact-number]').textContent = i + 1; });
    status.textContent = `Характеристик в форме: ${rows.filter(row => field(row, 'code').value).length}`;
    add.disabled = Number(total.value) >= 100;
  }
  function initialize(row) {
    row.querySelector('.semantic-delete').hidden = true;
    const remove = row.querySelector('[data-remove-fact]');
    const paste = row.querySelector('[data-paste-quote]');
    remove.hidden = paste.hidden = false;
    row.addEventListener('change', event => {
      if (event.target === field(row, 'value_bool') && ['current', 'negated'].includes(field(row, 'state').value)) {
        field(row, 'state').value = field(row, 'value_bool').value === 'no' ? 'negated' : 'current';
      }
      update(row, event.target === field(row, 'code'));
      count();
    });
    remove.addEventListener('click', () => {
      field(row, 'DELETE').checked = true;
      row.hidden = true;
      count();
      add.focus();
    });
    paste.addEventListener('click', () => {
      if (!selectedQuote) { status.textContent = 'Сначала выделите нужную фразу в описании выше.'; return; }
      const quote = field(row, 'quote');
      quote.value = selectedQuote;
      quote.focus();
      status.textContent = 'Выделенная фраза вставлена. Проверьте, что в ней есть характеристика и значение.';
    });
    update(row);
  }
  list.querySelectorAll('[data-fact-row]').forEach(initialize);
  add.hidden = false;
  add.addEventListener('click', () => {
    const index = Number(total.value);
    if (index >= 100) return;
    const template = document.querySelector('#semantic-empty-fact');
    const holder = document.createElement('template');
    holder.innerHTML = template.innerHTML.replaceAll('__prefix__', String(index));
    const row = holder.content.querySelector('[data-fact-row]');
    list.append(row);
    total.value = index + 1;
    initialize(row);
    count();
    field(row, 'code').focus();
  });
  count();
})();
