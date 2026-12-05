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
  const openArticleReader = w.Views.openArticleReader.bind(w.Views);
  await settle();

  const source = [
    '## عنوان اصلی',
    '',
    'پاراگراف اول',
    'ادامه همان پاراگراف',
    '',
    '> یک نقل‌قول آموزشی',
    '',
    'پرسش: آیا ثبت حد ضرر ضروری است؟',
    'پاسخ: بله؛ حد ضرر باید قبل از ورود به معامله مشخص شود.',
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
  check('syntax maps to heading, paragraphs, quote, FAQ and two list blocks',
    types.join(',') === 'heading,paragraph,quote,faq,list,list,paragraph', types.join(','));
  check('FAQ parser stores one distinct question and answer block',
    documentModel.blocks[3].type === 'faq' &&
    documentModel.blocks[3].question === 'آیا ثبت حد ضرر ضروری است؟' &&
    documentModel.blocks[3].answer === 'بله؛ حد ضرر باید قبل از ورود به معامله مشخص شود.');
  const incompleteFaq = w.Modals._articleTextToDocument('پرسش: سوال ناقص؟\nپاسخ:\n\nمتن عادی');
  check('empty FAQ answer is not silently accepted as a valid answer',
    !incompleteFaq.blocks.some(block => block.type === 'faq') &&
    incompleteFaq.blocks[0].type === 'paragraph' &&
    incompleteFaq.blocks[0].text === 'پرسش: سوال ناقص؟');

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
  check('FAQ renderer uses native disclosure HTML and escapes both fields',
    html.includes('<details class="article-faq">') && html.includes('<summary>آیا ثبت حد ضرر ضروری است؟</summary>') &&
    html.includes('<div class="article-faq-answer">بله؛ حد ضرر باید قبل از ورود به معامله مشخص شود.</div>') &&
    !html.includes('FAQPage'));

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
  const authorNameInput = w.document.getElementById('articleAuthorName');
  const authorTypeInput = w.document.getElementById('articleAuthorType');
  const sourcesInput = w.document.getElementById('articleSources');
  const tagsInput = w.document.getElementById('articleTags');
  const advancedFields = w.document.getElementById('articleAdvancedFields');
  const createStatus = w.document.getElementById('articleStatus');
  const createSubmit = w.document.getElementById('btnSubmitArticle');
  const createStatusHelp = w.document.getElementById('articleStatusHelp');
  check('optional article metadata stays inside one collapsed advanced section',
    Boolean(advancedFields && !advancedFields.open && advancedFields.contains(slugInput) &&
      advancedFields.contains(sourcesInput) && advancedFields.contains(tagsInput)));
  check('new articles start as private drafts with an explicit save action',
    createStatus.value === 'draft' && createSubmit.textContent.trim() === 'ذخیرهٔ پیش‌نویس' &&
      createStatusHelp.textContent.includes('فقط برای مدیران'),
    [createStatus.value, createSubmit.textContent.trim(), createStatusHelp.textContent].join(' | '));
  createStatus.value = 'published';
  w.Modals.updateArticleSubmitLabel();
  check('choosing public status makes the all-users action explicit',
    createSubmit.textContent.trim() === 'انتشار برای همهٔ کاربران' &&
      createStatusHelp.textContent.includes('برای همهٔ کاربران'));
  createStatus.value = 'draft';
  w.Modals.updateArticleSubmitLabel();
  check('new article form exposes SEO, ALT, slug, author, source and tag fields',
    Boolean(seoInput && altInput && slugInput && authorNameInput && authorTypeInput && sourcesInput &&
      tagsInput && seoInput.maxLength === 300 && altInput.maxLength === 300 &&
      slugInput.maxLength === 100 && authorNameInput.maxLength === 120 &&
      tagsInput.maxLength === 400));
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
  const sourcesParse = w.Modals._articleSourcesFromText(
    'راهنمای معتبر | https://example.org/guide\nمقاله مرجع | https://research.example.net/report'
  );
  check('source editor parses labelled HTTPS references into structured data',
    !sourcesParse.error && sourcesParse.sources.length === 2 &&
    sourcesParse.sources[0].label === 'راهنمای معتبر');
  check('source editor rejects insecure HTTP and malformed URLs',
    Boolean(w.Modals._articleSourcesFromText('ناامن | http://example.org').error) &&
    Boolean(w.Modals._articleSourcesFromText('خراب | not-a-url').error));
  check('source editor rejects duplicate URLs and more than ten entries',
    Boolean(w.Modals._articleSourcesFromText('A | https://same.example\nB | https://same.example').error) &&
    Boolean(w.Modals._articleSourcesFromText(
      Array.from({length: 11}, (_, i) => 'S' + i + ' | https://s' + i + '.example').join('\n')
    ).error));
  const tagParse = w.Modals._articleTagsFromText('مدیریت ریسک\nتحلیل تکنیکال');
  check('tag editor parses valid Persian tags',
    !tagParse.error && tagParse.tags.length === 2 && tagParse.tags[0] === 'مدیریت ریسک');
  check('tag editor rejects normalized duplicates, unsafe punctuation and oversized lists',
    Boolean(w.Modals._articleTagsFromText('مدیریت ریسک\nمدیریت  ریسک').error) &&
    Boolean(w.Modals._articleTagsFromText('ریسک/خطر').error) &&
    Boolean(w.Modals._articleTagsFromText(Array.from({length: 9}, (_, i) => 'موضوع ' + i).join('\n')).error));
  check('tag editor rejects a tag above forty characters',
    Boolean(w.Modals._articleTagsFromText('الف'.repeat(41)).error));
  const historySourcesHtml = w.Modals._articleSourcesHtml([
    { label: '<img src=x onerror=alert(1)>', url: 'https://safe.example/source' }
  ]);
  check('version history source labels and URLs are rendered as escaped text',
    historySourcesHtml.includes('&lt;img') && !historySourcesHtml.includes('<img'));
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
  authorNameInput.value = 'تیم تحریریه';
  authorTypeInput.value = 'Organization';
  sourcesInput.value = 'راهنمای معتبر | https://example.org/guide';
  tagsInput.value = 'مدیریت ریسک\nتحلیل تکنیکال';
  editor.value = 'مرحله اول\nمرحله دوم';
  await w.Modals._submitNewArticle_impl();
  const createRequest = requests.find(item => item.method === 'POST' && item.url === '/site/content/articles');
  check('create form submits SEO description and image ALT to the API',
    createRequest && createRequest.body.seo_description === seoInput.value &&
    createRequest.body.image_alt === altInput.value &&
    createRequest.body.slug === slugInput.value &&
    createRequest.body.author_name === 'تیم تحریریه' &&
    createRequest.body.author_type === 'Organization' &&
    createRequest.body.tags.length === 2 &&
    createRequest.body.tags[0] === 'مدیریت ریسک' &&
    createRequest.body.sources.length === 1 &&
    createRequest.body.sources[0].url === 'https://example.org/guide' &&
    createRequest.body.status === 'draft');

  w.App.state.articles = [{
    id: 42, title: 'مقالهٔ ویرایشی', body: 'متن قبلی', image: null, status: 'published',
    version: 3, seo_description: 'خلاصهٔ قبلی', image_alt: 'تصویر قبلی',
    slug: 'old-article-slug', author_name: 'نویسنده قبلی', author_type: 'Person',
    sources: [{ label: 'مرجع قبلی', url: 'https://old.example/reference' }],
    tags: ['مدیریت ریسک', 'تحلیل تکنیکال']
  }];
  w.Modals.openEditArticleModal(42);
  const editAdvancedFields = w.document.getElementById('articleAdvancedFields');
  const editStatus = w.document.getElementById('articleStatus');
  const editSubmit = w.document.getElementById('btnSubmitArticle');
  check('edit form keeps advanced metadata collapsed without losing saved values',
    Boolean(editAdvancedFields && !editAdvancedFields.open &&
      editAdvancedFields.contains(w.document.getElementById('articleTags')) &&
      w.document.getElementById('articleTags').value === 'مدیریت ریسک\nتحلیل تکنیکال'));
  check('editing a published article describes the action as saving changes',
    editStatus.value === 'published' && editSubmit.textContent.trim() === 'ذخیرهٔ تغییرات');
  editStatus.value = 'draft';
  w.Modals.updateArticleSubmitLabel('published');
  check('changing a published article to draft is labelled clearly',
    editSubmit.textContent.trim() === 'ذخیره به‌صورت پیش‌نویس' &&
      w.document.getElementById('articleStatusHelp').textContent.includes('فقط برای مدیران'));
  editStatus.value = 'published';
  w.Modals.updateArticleSubmitLabel('published');
  check('edit form restores saved SEO description and image ALT',
    w.document.getElementById('articleSeoDescription').value === 'خلاصهٔ قبلی' &&
    w.document.getElementById('articleImageAlt').value === 'تصویر قبلی' &&
    w.document.getElementById('articleSlug').value === 'old-article-slug' &&
    w.document.getElementById('articleAuthorName').value === 'نویسنده قبلی' &&
    w.document.getElementById('articleAuthorType').value === 'Person' &&
    w.document.getElementById('articleSources').value === 'مرجع قبلی | https://old.example/reference' &&
    w.document.getElementById('articleTags').value === 'مدیریت ریسک\nتحلیل تکنیکال');
  check('edit form preview uses the stable public article path and saved metadata',
    w.document.getElementById('articleSeoPreviewSite').textContent === '/academy/articles/42/old-article-slug' &&
    w.document.getElementById('articleSeoPreviewTitle').textContent === 'مقالهٔ ویرایشی' &&
    w.document.getElementById('articleSeoPreviewDescription').textContent === 'خلاصهٔ قبلی');
  w.document.getElementById('articleSeoDescription').value = 'خلاصهٔ ویرایش‌شده';
  w.document.getElementById('articleImageAlt').value = 'تصویر جدید';
  w.document.getElementById('articleSlug').value = 'new-article-slug';
  w.document.getElementById('articleAuthorName').value = 'نویسنده تازه';
  w.document.getElementById('articleAuthorType').value = 'Person';
  w.document.getElementById('articleSources').value = 'منبع تازه | https://new.example/source';
  w.document.getElementById('articleTags').value = 'مدیریت ریسک\nروان‌شناسی معامله‌گری';
  w.document.getElementById('articleBody').value = 'متن تازه';
  w.Views.renderAcademy = async () => {};
  w.Views.openArticleReader = () => {};
  await w.Modals._submitEditArticle_impl(42);
  const editRequest = requests.find(item => item.method === 'PATCH' && item.url === '/site/content/articles/42');
  check('edit form sends updated editorial metadata with expected version',
    editRequest && editRequest.body.seo_description === 'خلاصهٔ ویرایش‌شده' &&
    editRequest.body.image_alt === 'تصویر جدید' &&
    editRequest.body.slug === 'new-article-slug' &&
    editRequest.body.author_name === 'نویسنده تازه' &&
    editRequest.body.author_type === 'Person' &&
    editRequest.body.sources.length === 1 &&
    editRequest.body.sources[0].label === 'منبع تازه' &&
    editRequest.body.tags.length === 2 &&
    editRequest.body.tags[1] === 'روان‌شناسی معامله‌گری' &&
    editRequest.body.expected_version === 3);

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

  editorForToolbar.value = 'آیا ثبت اطلاعات منبع ضروری است؟';
  editorForToolbar.setSelectionRange(0, editorForToolbar.value.length);
  w.Modals.applyArticleFormat('faq');
  const faqToolbarModel = w.Modals._articleTextToDocument(editorForToolbar.value);
  check('FAQ toolbar inserts an editable question and answer template',
    faqToolbarModel.blocks.length === 1 && faqToolbarModel.blocks[0].type === 'faq' &&
    faqToolbarModel.blocks[0].question === 'آیا ثبت اطلاعات منبع ضروری است؟' &&
    faqToolbarModel.blocks[0].answer === 'پاسخ را اینجا بنویسید');
  check('FAQ formatting button is available in the article toolbar',
    Boolean(w.document.querySelector('#articleEditorToolbar button[onclick*="faq"]')));

  w.App.state.academyTab = 'articles';
  w.App.state.articles = [{
    id: 81, title: 'مقالهٔ دسترس‌پذیر', body: 'متن مقاله', status: 'published'
  }];
  await w.Views.renderAcademy();
  const articleCard = w.document.querySelector('.article-grid-card');
  check('academy article cards are semantic buttons with an accessible name',
    Boolean(articleCard && articleCard.tagName === 'BUTTON' && articleCard.type === 'button' &&
      articleCard.getAttribute('aria-label') === 'مطالعه مقاله: مقالهٔ دسترس‌پذیر'));

  w.App.state.articles = [{
    id: 77, title: 'مقاله با منابع', body: 'متن مقاله', image: null, status: 'published',
    tags: ['مدیریت ریسک', '<img src=x onerror=alert(2)>'],
    author_name: 'نویسنده <script>alert(1)</script>', author_type: 'Person',
    sources: [
      { label: 'مرجع امن', url: 'https://safe.example/reference' },
      { label: '<img src=x onerror=alert(1)>', url: 'https://safe.example/escaped-label' },
      { label: 'لینک ناامن', url: 'javascript:alert(1)' }
    ]
  }, {
    id: 78, title: 'مقاله مرتبط', body: 'محتوای مرتبط', status: 'published',
    tags: ['مدیریت ریسک']
  }, {
    id: 79, title: 'پیش‌نویس هم‌برچسب', body: 'پیش‌نویس', status: 'draft',
    tags: ['مدیریت ریسک']
  }, {
    id: 80, title: 'مقاله نامرتبط', body: 'محتوای دیگر', status: 'published',
    tags: ['بازارهای دیگر']
  }];
  openArticleReader(77);
  const readerHtml = w.document.getElementById('sheetContent').innerHTML;
  check('Telegram article reader displays an escaped author byline',
    readerHtml.includes('نویسنده &lt;script&gt;alert(1)&lt;/script&gt;') &&
    !readerHtml.includes('<script>alert(1)</script>'));
  check('Telegram article reader renders escaped topic tags',
    readerHtml.includes('article-reader-tags') &&
    readerHtml.includes('مدیریت ریسک') &&
    readerHtml.includes('&lt;img src=x onerror=alert(2)&gt;') &&
    !readerHtml.includes('<img src=x onerror=alert(2)>'));
  check('Telegram article reader links only published shared-tag articles',
    readerHtml.includes('article-reader-related') &&
    readerHtml.includes('مقاله مرتبط') &&
    readerHtml.includes('Views.openArticleReader(78)') &&
    !readerHtml.includes('پیش‌نویس هم‌برچسب') &&
    !readerHtml.includes('Views.openArticleReader(80)'));
  check('Telegram article reader exposes safe HTTPS source links',
    readerHtml.includes('href="https://safe.example/reference"') &&
    readerHtml.includes('rel="noopener noreferrer"') &&
    readerHtml.includes('مرجع امن'));
  check('Telegram article reader escapes source labels and drops insecure URL schemes',
    readerHtml.includes('&lt;img src=x onerror=alert(1)&gt;') &&
    !readerHtml.includes('<img src=x onerror=alert(1)>') &&
    !readerHtml.includes('href="javascript:alert(1)"'));

  console.log('CMS rich-content UI regression tests complete.');
})().catch(error => {
  console.error(error && error.stack || error);
  process.exitCode = 1;
});
