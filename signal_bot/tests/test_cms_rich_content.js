// Tests for the constrained CMS block editor and safe renderer.
const { createApp, settle } = require('./webapp_dom.js');

const check = (name, condition, detail = '') => {
  if (!condition) {
    console.error('FAIL:', name, detail);
    process.exitCode = 1;
  } else {
    console.log('PASS:', name);
  }
};

(async () => {
  const { w } = await createApp();
  await settle();

  const source = [
    '## عنوان اصلی',
    '',
    'پاراگراف اول',
    'ادامه همان پاراگراف',
    '',
    '> یک نقل‌قول آموزشی',
    '',
    '- نکته اول',
    '- نکته دوم',
    '',
    '1. مرحله اول',
    '2. مرحله دوم',
    '',
    'متن دارای <script>alert("x")</script>'
  ].join('\n');

  const documentModel = w.Modals._articleTextToDocument(source);
  const types = documentModel.blocks.map(block => block.type);
  check('syntax maps to heading, paragraphs, quote and two list blocks',
    types.join(',') === 'heading,paragraph,quote,list,list,paragraph', types.join(','));

  const roundTrip = w.Modals._articleDocumentToText(documentModel);
  const reparsed = w.Modals._articleTextToDocument(roundTrip);
  check('editor round-trip preserves the structured block model',
    JSON.stringify(reparsed) === JSON.stringify(documentModel));

  const html = w.Views.renderArticleContent(documentModel, '');
  check('renderer escapes attacker-controlled HTML',
    html.includes('&lt;script&gt;') && !html.includes('<script>'), html.slice(-100));
  check('renderer emits only expected semantic block tags',
    html.includes('<h2>') && html.includes('<blockquote>') &&
    html.includes('<ul>') && html.includes('<ol>'));

  const legacyHtml = w.Views.renderArticleContent(null, 'متن قدیمی <img src=x onerror=alert(1)>');
  check('legacy plain-text articles remain visible but escaped',
    legacyHtml.includes('&lt;img') && !legacyHtml.includes('<img'));

  const empty = w.Modals._articleTextToDocument(' \n\n ');
  check('empty content produces no blocks for API validation to reject',
    Array.isArray(empty.blocks) && empty.blocks.length === 0);

  w.Modals.openAddArticleModal();
  const editor = w.document.getElementById('articleBody');
  editor.value = 'مرحله اول\nمرحله دوم';
  editor.setSelectionRange(0, editor.value.length);
  w.Modals.applyArticleFormat('ol');
  check('toolbar numbers each selected line in order',
    editor.value === '1. مرحله اول\n2. مرحله دوم', editor.value);

  w.Modals.toggleArticlePreview();
  const preview = w.document.getElementById('articlePreview');
  const previewContent = w.document.getElementById('articlePreviewContent');
  check('preview switches from textarea to formatted content',
    preview.hidden === false && editor.hidden === true && previewContent.innerHTML.includes('<ol>'));
  check('formatting controls are disabled while preview is active',
    [...w.document.querySelectorAll('#articleEditorToolbar button:not(#articlePreviewToggle)')].every(button => button.disabled));
  w.Modals.toggleArticlePreview();
  check('returning from preview restores the editor and toolbar',
    preview.hidden === true && editor.hidden === false &&
    [...w.document.querySelectorAll('#articleEditorToolbar button:not(#articlePreviewToggle)')].every(button => !button.disabled));

  console.log('CMS rich-content UI regression tests complete.');
})().catch(error => {
  console.error(error && error.stack || error);
  process.exitCode = 1;
});
