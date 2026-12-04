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
  const { w, requests } = await createApp();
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
  const seoInput = w.document.getElementById('articleSeoDescription');
  const altInput = w.document.getElementById('articleImageAlt');
  const slugInput = w.document.getElementById('articleSlug');
  check('new article form exposes SEO, ALT and readable slug inputs',
    Boolean(seoInput && altInput && slugInput && seoInput.maxLength === 300 &&
      altInput.maxLength === 300 && slugInput.maxLength === 100));
  const titleInput = w.document.getElementById('articleTitle');
  check('new article form includes live search snippet and character counter',
    Boolean(w.document.getElementById('articleSeoPreviewTitle') &&
      w.document.getElementById('articleSeoPreviewDescription') &&
      w.document.getElementById('articleSeoDescriptionCounter')));
  slugInput.value = 'custom-article-slug';
  w.Modals.updateArticleSeoPreview();
  check('create preview includes the entered readable slug without a guessed hostname',
    w.document.getElementById('articleSeoPreviewSite').textContent ===
      '/academy/articles/{شناسه پس از ذخیره}/custom-article-slug');
  titleInput.value = '<svg onload=alert(1)>عنوان</svg>';
  seoInput.value = 'خلاصهٔ اختصاصی مقاله برای موتور جست‌وجو';
  editor.value = 'متن خلاصه برای زمانی که SEO description خالی باشد';
  w.Modals.updateArticleSeoPreview();
  const previewTitle = w.document.getElementById('articleSeoPreviewTitle');
  const previewDescription = w.document.getElementById('articleSeoPreviewDescription');
  const previewSite = w.document.getElementById('articleSeoPreviewSite');
  const counter = w.document.getElementById('articleSeoDescriptionCounter');
  check('snippet preview uses text nodes and does not interpret admin input as HTML',
    previewTitle.textContent === titleInput.value && !previewTitle.querySelector('svg'));
  check('snippet preview displays the custom SEO description',
    previewDescription.textContent === seoInput.value);
  check('new article preview uses a placeholder public URL, not a guessed host',
    previewSite.textContent === '/academy/articles/{شناسه پس از ذخیره}/custom-article-slug');
  check('SEO description counter reflects the 300-character limit',
    counter.textContent.includes('از ۳۰۰ نویسه'));
  seoInput.value = '';
  w.Modals.updateArticleSeoPreview();
  check('empty SEO description previews a plain-text excerpt from the article body',
    previewDescription.textContent === editor.value.replace(/\s+/g, ' ').trim().slice(0, 160));
  titleInput.value = 'مقالهٔ آزمایشی';
  seoInput.value = 'خلاصهٔ اختصاصی مقاله برای موتور جست‌وجو';
  altInput.value = 'نمودار نمونهٔ آموزشی';
  slugInput.value = 'custom-article-slug';
  editor.value = 'مرحله اول\nمرحله دوم';
  await w.Modals._submitNewArticle_impl();
  const createRequest = requests.find(item => item.method === 'POST' && item.url === '/site/content/articles');
  check('create form submits SEO description and image ALT to the API',
    createRequest && createRequest.body.seo_description === seoInput.value &&
    createRequest.body.image_alt === altInput.value &&
    createRequest.body.slug === slugInput.value);

  w.App.state.articles = [{
    id: 42, title: 'مقالهٔ ویرایشی', body: 'متن قبلی', image: null, status: 'published',
    version: 3, seo_description: 'خلاصهٔ قبلی', image_alt: 'تصویر قبلی',
    slug: 'old-article-slug'
  }];
  w.Modals.openEditArticleModal(42);
  check('edit form restores saved SEO description and image ALT',
    w.document.getElementById('articleSeoDescription').value === 'خلاصهٔ قبلی' &&
    w.document.getElementById('articleImageAlt').value === 'تصویر قبلی' &&
    w.document.getElementById('articleSlug').value === 'old-article-slug');
  check('edit form preview uses the stable public article path and saved metadata',
    w.document.getElementById('articleSeoPreviewSite').textContent === '/academy/articles/42/old-article-slug' &&
    w.document.getElementById('articleSeoPreviewTitle').textContent === 'مقالهٔ ویرایشی' &&
    w.document.getElementById('articleSeoPreviewDescription').textContent === 'خلاصهٔ قبلی');
  w.document.getElementById('articleSeoDescription').value = 'خلاصهٔ ویرایش‌شده';
  w.document.getElementById('articleImageAlt').value = 'تصویر جدید';
  w.document.getElementById('articleSlug').value = 'new-article-slug';
  w.document.getElementById('articleBody').value = 'متن تازه';
  w.Views.renderAcademy = async () => {};
  w.Views.openArticleReader = () => {};
  await w.Modals._submitEditArticle_impl(42);
  const editRequest = requests.find(item => item.method === 'PATCH' && item.url === '/site/content/articles/42');
  check('edit form sends updated editorial metadata with expected version',
    editRequest && editRequest.body.seo_description === 'خلاصهٔ ویرایش‌شده' &&
    editRequest.body.image_alt === 'تصویر جدید' &&
    editRequest.body.slug === 'new-article-slug' && editRequest.body.expected_version === 3);

  w.Modals.openAddArticleModal();
  const editorForToolbar = w.document.getElementById('articleBody');
  editorForToolbar.value = 'مرحله اول\nمرحله دوم';
  editorForToolbar.setSelectionRange(0, editorForToolbar.value.length);
  w.Modals.applyArticleFormat('ol');
  check('toolbar numbers each selected line in order',
    editorForToolbar.value === '1. مرحله اول\n2. مرحله دوم', editorForToolbar.value);

  w.Modals.toggleArticlePreview();
  const preview = w.document.getElementById('articlePreview');
  const previewContent = w.document.getElementById('articlePreviewContent');
  check('preview switches from textarea to formatted content',
    preview.hidden === false && editorForToolbar.hidden === true && previewContent.innerHTML.includes('<ol>'));
  check('formatting controls are disabled while preview is active',
    [...w.document.querySelectorAll('#articleEditorToolbar button:not(#articlePreviewToggle)')].every(button => button.disabled));
  w.Modals.toggleArticlePreview();
  check('returning from preview restores the editor and toolbar',
    preview.hidden === true && editorForToolbar.hidden === false &&
    [...w.document.querySelectorAll('#articleEditorToolbar button:not(#articlePreviewToggle)')].every(button => !button.disabled));

  console.log('CMS rich-content UI regression tests complete.');
})().catch(error => {
  console.error(error && error.stack || error);
  process.exitCode = 1;
});
