// Shared controls for long text in self-contained reports.
function copyTextButton(parent, value) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = '复制全文';
  const status = document.createElement('span');
  status.className = 'copy-status';
  status.setAttribute('aria-live', 'polite');
  button.onclick = async () => {
    try {
      if (!navigator.clipboard) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(value);
    } catch (_) {
      const field = document.createElement('textarea');
      field.value = value;
      field.className = 'copy-field';
      document.body.append(field);
      field.select();
      let copied = false;
      try { copied = document.execCommand('copy'); } catch (_) {}
      field.remove();
      button.focus();
      if (!copied) {
        const manual = document.createElement('textarea');
        manual.value = value;
        manual.setAttribute('aria-label', '请选择并复制全文');
        parent.append(manual);
        manual.focus();
        manual.select();
        status.textContent = '请手动复制选中的文本';
        return;
      }
    }
    status.textContent = '已复制';
  };
  parent.append(button, status);
}

function previewText(parent, value, lines = 2) {
  const text = String(value ?? '');
  const content = document.createElement('span');
  content.className = 'preview-content lines-' + lines;
  content.textContent = text;
  parent.append(content);
  if (text.length <= (lines === 1 ? 30 : 70) && !text.includes('\n')) {
    content.classList.add('expanded');
    return;
  }
  const controls = document.createElement('span');
  controls.className = 'preview-controls';
  const toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.textContent = '展开';
  toggle.title = '界面折叠，展开查看完整保存值';
  toggle.setAttribute('aria-expanded', 'false');
  toggle.onclick = () => {
    const expanded = toggle.getAttribute('aria-expanded') === 'true';
    toggle.setAttribute('aria-expanded', String(!expanded));
    toggle.textContent = expanded ? '展开' : '收起';
    content.classList.toggle('expanded', !expanded);
  };
  controls.append(toggle);
  copyTextButton(controls, text);
  parent.append(controls);
}

function enhancePreviews(root = document) {
  for (const node of root.querySelectorAll('[data-preview]')) {
    const text = node.textContent;
    const lines = Number(node.dataset.preview) || 2;
    node.removeAttribute('data-preview');
    node.replaceChildren();
    previewText(node, text, lines);
  }
  for (const node of root.querySelectorAll('[data-copy-source]')) {
    node.removeAttribute('data-copy-source');
    copyTextButton(node.parentElement, node.textContent);
  }
}
