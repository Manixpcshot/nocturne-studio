import './creative-studio.css';

type Mode = 'mesh-image' | 'mesh-text' | 'vector' | 'music';
type Model = { id: string; kind: Mode; name: string; ready: boolean; size_gb: number; license: string; gated: boolean };
type Output = { name: string; bytes: number; time: number };
type Api = {
  call<T>(action: string, payload?: Record<string, unknown>): Promise<T>;
  busy(): boolean;
  setBusy(value: boolean, label?: string): void;
  english(): boolean;
  device(): string;
  stop(): Promise<boolean>;
};

const modes = [
  ['mesh-image', 'عکس به سه‌بعدی', 'Image to 3D', 'ImagePlus', 'GLB'],
  ['mesh-text', 'متن به سه‌بعدی', 'Text to 3D', 'Blocks', 'GLB'],
  ['vector', 'عکس به SVG', 'Image to SVG', 'Aperture', 'SVG'],
  ['music', 'متن به موسیقی', 'Text to music', 'AudioLines', 'WAV'],
] as const;
type SymbolName = typeof modes[number][3];

export function creativePage(icon: (name: SymbolName) => string) {
  return `<section class="view" id="creative-view">
    <header class="section-head"><h1>ابزارهای خلاق</h1></header>
    <div class="creative-modes" role="group">${modes.map(([id, , , symbol, format]) =>
      `<button type="button" class="small-button" data-creative-mode="${id}">${icon(symbol)}<span></span><b>${format}</b></button>`).join('')}</div>
    <div class="creative-grid">
      <form class="creative-controls">
        <h2 id="creative-title"></h2>
        <label id="creative-photo-label" for="creative-photo">
          <span></span><input id="creative-photo" type="file" accept="image/png,image/jpeg,image/webp">
          <img id="creative-source" hidden alt="">
        </label>
        <label id="creative-prompt-label" for="creative-prompt"><span></span>
          <textarea id="creative-prompt" dir="auto" maxlength="1000" rows="4"></textarea>
        </label>
        <label for="creative-model"><span id="creative-model-label"></span><select id="creative-model"></select></label>
        <p id="creative-model-info"></p>
        <a id="creative-card-link" target="_blank" rel="noopener noreferrer"></a>
        <label id="creative-options-label" for="creative-options"><span></span><select id="creative-options"></select></label>
        <div class="creative-actions">
          <button type="button" id="creative-prepare" class="small-button" data-work></button>
          <button type="submit" id="creative-generate" class="primary-button" data-work></button>
          <button type="button" id="creative-stop" class="small-button" hidden></button>
        </div>
        <p id="creative-status" role="status" dir="auto"></p>
        <progress id="creative-progress" hidden></progress>
      </form>
      <div class="creative-results">
        <header><h2 id="creative-result-title"></h2><button class="small-button" type="button" id="creative-folder"></button></header>
        <div id="creative-preview"></div>
        <a id="creative-save" class="small-button" hidden></a>
        <h3 id="creative-history-title"></h3>
        <ul id="creative-history"></ul>
      </div>
    </div>
  </section>`;
}

export function mountCreative(api: Api) {
  const view = document.querySelector<HTMLElement>('#creative-view')!;
  const get = <T extends HTMLElement = HTMLElement>(id: string) => view.querySelector<T>(`#${id}`)!;
  const photo = get<HTMLInputElement>('creative-photo');
  const source = get<HTMLImageElement>('creative-source');
  const prompt = get<HTMLTextAreaElement>('creative-prompt');
  const select = get<HTMLSelectElement>('creative-model');
  const options = get<HTMLSelectElement>('creative-options');
  const prepare = get<HTMLButtonElement>('creative-prepare');
  const generate = get<HTMLButtonElement>('creative-generate');
  const stop = get<HTMLButtonElement>('creative-stop');
  const preview = get('creative-preview');
  const save = get<HTMLAnchorElement>('creative-save');
  const card = get<HTMLAnchorElement>('creative-card-link');
  const status = get('creative-status');
  const progressBar = get<HTMLProgressElement>('creative-progress');
  const buttons = Array.from(view.querySelectorAll<HTMLButtonElement>('[data-creative-mode]'));
  const historyList = get('creative-history');
  let mode: Mode = 'mesh-image';
  let catalog: Model[] = [];
  let history: Output[] = [];
  let sourceUrl = '';
  let resultUrl = '';
  let disposeMesh: (() => void) | undefined;
  let previewRequest = 0;
  let previousLanguage: boolean | undefined;
  let installingModel = false;
  const selectedModels: Partial<Record<Mode, string>> = {};
  const selectedSettings: Partial<Record<Mode, string>> = {};
  const prompts: Partial<Record<Mode, string>> = {};
  const tr = (en: string, fa: string) => api.english() ? en : fa;
  const label = (id: string, text: string) => { get(id).querySelector('span')!.textContent = text; };
  const setStatus = (message: string, error = false) => {
    status.textContent = message;
    status.dataset.error = String(error);
  };
  const idlePreview = () => tr('Choose an output to preview it here.', 'یک خروجی را برای پیش‌نمایش انتخاب کن.');
  const setDisabled = (button: HTMLButtonElement, disabled: boolean) => {
    button.dataset.staticDisabled = disabled ? '1' : '';
    button.disabled = disabled || api.busy();
  };

  function updateModel() {
    const model = catalog.find(item => item.id === select.value);
    const ready = Boolean(model?.ready);
    const format = new Intl.NumberFormat(api.english() ? 'en-US' : 'fa-IR', { maximumFractionDigits: 2 });
    const content = model ? [
      model.ready ? tr('Ready', 'آماده') : model.size_gb ? tr(`Download ≈ ${format.format(model.size_gb)} GB`, `دانلود حدود ${format.format(model.size_gb)} گیگابایت`) : tr('Engine setup required', 'نیاز به نصب موتور'),
      model.license,
      ...(model.gated && !ready ? [tr('Accept access on Hugging Face and sign in from the model library.', 'شرایط مدل را در هاگینگ فیس بپذیر و از کتابخانهٔ مدل‌ها وارد حساب شو.')] : []),
    ] : [];
    get('creative-model-info').textContent = content.join(' · ');
    card.hidden = !model;
    if (model) card.href = model.id === 'vtracer' ? 'https://github.com/visioncortex/vtracer' : `https://huggingface.co/${model.id}`;
    prepare.textContent = ready ? tr('Installed', 'نصب شده') : tr('Install selected model or engine', 'نصب مدل یا موتور انتخاب‌شده');
    setDisabled(prepare, !model || ready);
    setDisabled(generate, !ready);
  }

  function renderHistory() {
    const locale = api.english() ? 'en-US' : 'fa-IR';
    const rows = history.filter(item => item.name.startsWith(`${mode}-`));
    const dateFormat = new Intl.DateTimeFormat(locale, { dateStyle: 'short', timeStyle: 'short' });
    historyList.replaceChildren(...rows.map(item => {
      const row = document.createElement('li');
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'small-button';
      button.textContent = item.name;
      button.dir = 'ltr';
      button.onclick = () => void show(item);
      const date = document.createElement('time');
      date.textContent = dateFormat.format(item.time);
      row.append(button, date);
      return row;
    }));
    if (!rows.length) {
      const empty = document.createElement('li');
      empty.textContent = tr('No saved outputs for this tool.', 'این ابزار هنوز خروجی ذخیره‌شده ندارد.');
      historyList.append(empty);
    }
  }

  function renderMode() {
    const isImage = mode === 'mesh-image' || mode === 'vector';
    buttons.forEach((button, index) => {
      const [, fa, en] = modes[index];
      button.querySelector('span')!.textContent = tr(en, fa);
      button.setAttribute('aria-pressed', String(modes[index][0] === mode));
    });
    const chosen = modes.find(item => item[0] === mode)!;
    get('creative-title').textContent = tr(chosen[2], chosen[1]);
    get('creative-photo-label').hidden = !isImage;
    get('creative-prompt-label').hidden = isImage;
    label('creative-photo-label', tr('Source image · up to 12 MiB', 'تصویر ورودی تا ۱۲ مگابایت'));
    label('creative-prompt-label', tr('English prompt', 'پرامپت انگلیسی'));
    prompt.placeholder = mode === 'music'
      ? tr('Slow ambient synth, warm bass, no vocals', 'مثلاً: Slow ambient synth, warm bass, no vocals')
      : tr('A low-poly blue ceramic teapot', 'مثلاً: A low-poly blue ceramic teapot');
    get('creative-model-label').textContent = tr('Model or engine', 'مدل یا موتور');
    card.textContent = tr('Model card or engine details ↗', 'صفحهٔ مدل یا موتور ↗');
    select.replaceChildren(...catalog.filter(item => item.kind === mode).map(item => new Option(item.name, item.id)));
    if (selectedModels[mode]) select.value = selectedModels[mode]!;
    if (select.selectedIndex === -1 && select.options.length) select.selectedIndex = 0;
    const values = mode === 'vector'
      ? [['color', tr('Color with smooth curves', 'رنگی با منحنی نرم')], ['silhouette', tr('Black and white', 'سیاه‌وسفید')], ['illustration', tr('Simplified illustration', 'تصویرسازی ساده')]]
      : mode === 'music'
        ? [4, 8, 15, 25].map(value => [String(value), tr(`${value} seconds`, `${value.toLocaleString('fa-IR')} ثانیه`)])
        : [16, 32, 64].map(value => [String(value), value.toLocaleString(api.english() ? 'en-US' : 'fa-IR')]);
    label('creative-options-label', mode === 'vector' ? tr('Tracing style', 'سبک تبدیل')
      : mode === 'music' ? tr('Clip duration', 'مدت قطعه') : tr('Generation steps', 'تعداد مراحل'));
    options.replaceChildren(...values.map(([value, name]) => new Option(name, value)));
    options.value = selectedSettings[mode] || (mode === 'vector' ? 'color' : mode === 'music' ? '8' : '32');
    generate.textContent = tr(`Create ${chosen[4]}`, `ساخت ${chosen[4]}`);
    stop.textContent = tr('Stop', 'توقف');
    progressBar.setAttribute('aria-label', tr('Model download progress', 'پیشرفت دانلود مدل'));
    get('creative-result-title').textContent = tr('Output', 'خروجی');
    get('creative-folder').textContent = tr('Open output folder', 'باز کردن پوشهٔ خروجی');
    get('creative-history-title').textContent = tr('Recent outputs', 'خروجی‌های اخیر');
    save.textContent = tr('Save a copy', 'ذخیرهٔ یک نسخه');
    if (!resultUrl && !preview.childElementCount) preview.textContent = idlePreview();
    updateModel();
    renderHistory();
  }

  function clearPreview() {
    previewRequest++;
    disposeMesh?.();
    disposeMesh = undefined;
    if (resultUrl) URL.revokeObjectURL(resultUrl);
    resultUrl = '';
    preview.textContent = idlePreview();
    save.hidden = true;
    save.removeAttribute('href');
  }

  async function show(item: Output) {
    if (api.busy() || document.documentElement.classList.contains('privacy-cover')) return;
    clearPreview();
    const request = previewRequest;
    try {
      const { data } = await api.call<{ data: string }>('creative_preview', { name: item.name });
      if (request !== previewRequest) return;
      const extension = item.name.split('.').at(-1);
      const mime = extension === 'svg' ? 'image/svg+xml' : extension === 'wav' ? 'audio/wav' : 'model/gltf-binary';
      const contents = Uint8Array.from(atob(data), character => character.charCodeAt(0));
      resultUrl = URL.createObjectURL(new Blob([contents], { type: mime }));
      preview.replaceChildren();
      save.href = resultUrl;
      save.download = item.name;
      save.hidden = false;
      if (extension === 'glb') {
        const viewport = document.createElement('div');
        viewport.className = 'creative-mesh';
        preview.append(viewport);
        const { renderMesh } = await import('./creative-viewer');
        if (request !== previewRequest) return;
        const dispose = await renderMesh(viewport, contents.buffer, tr('3D preview. Drag to rotate and scroll to zoom.', 'پیش‌نمایش سه‌بعدی. برای چرخاندن بکش و برای بزرگ‌نمایی اسکرول کن.'));
        if (request !== previewRequest) dispose();
        else disposeMesh = dispose;
      } else if (extension === 'wav') {
        const audio = new Audio(resultUrl);
        audio.controls = true;
        preview.append(audio);
      } else {
        const svg = new Image();
        svg.src = resultUrl;
        svg.alt = item.name;
        preview.append(svg);
      }
    } catch (error) {
      if (request !== previewRequest) return;
      preview.textContent = tr('Preview unavailable. The output folder is still accessible.', 'پیش‌نمایش در دسترس نیست. می‌توانی پوشهٔ خروجی را باز کنی.');
      setStatus(String(error), true);
    }
  }

  async function refresh() {
    if (api.busy()) return;
    try {
      [catalog, history] = await Promise.all([api.call<Model[]>('creative_catalog'), api.call<Output[]>('creative_history')]);
      renderMode();
    } catch (error) { setStatus(String(error), true); }
  }

  buttons.forEach((button, index) => button.onclick = () => {
    if (api.busy() || mode === modes[index][0]) return;
    prompts[mode] = prompt.value;
    mode = modes[index][0];
    prompt.value = prompts[mode] || '';
    setStatus('');
    clearPreview();
    renderMode();
  });
  select.onchange = () => { selectedModels[mode] = select.value; updateModel(); };
  options.onchange = () => { selectedSettings[mode] = options.value; };
  photo.onchange = () => {
    if (sourceUrl) URL.revokeObjectURL(sourceUrl);
    const file = photo.files?.[0];
    sourceUrl = file && file.size <= 12 * 1024 ** 2 ? URL.createObjectURL(file) : '';
    source.hidden = !sourceUrl;
    if (sourceUrl) source.src = sourceUrl;
    else source.removeAttribute('src');
    if (file && !sourceUrl) setStatus(tr('Choose an image of up to 12 MiB.', 'تصویری تا ۱۲ مگابایت انتخاب کن.'), true);
    else setStatus('');
  };
  stop.onclick = async () => {
    try { await api.stop(); }
    catch (error) { setStatus(String(error), true); }
  };
  function work(active: boolean, message = '') {
    api.setBusy(active, message);
    stop.hidden = !active;
    for (const control of [photo, prompt, select, options]) control.disabled = active;
  }
  prepare.onclick = async () => {
    if (api.busy()) return;
    const model = select.value;
    const installing = tr('Installing selected model or engine…', 'در حال نصب مدل یا موتور انتخاب‌شده…');
    work(true, installing);
    installingModel = true;
    progressBar.removeAttribute('value');
    progressBar.hidden = false;
    setStatus(installing);
    try {
      catalog = await api.call<Model[]>('creative_prepare', { model_id: model });
      setStatus(tr('Ready to use.', 'آمادهٔ استفاده است.'));
    } catch (error) { setStatus(String(error), true); }
    finally {
      installingModel = false;
      progressBar.hidden = true;
      work(false);
      updateModel();
    }
  };
  view.querySelector('form')!.onsubmit = async event => {
    event.preventDefault();
    if (api.busy() || generate.disabled) return;
    const needsImage = mode === 'mesh-image' || mode === 'vector';
    const file = photo.files?.[0];
    if ((needsImage && (!file || !sourceUrl)) || (!needsImage && !prompt.value.trim())) {
      setStatus(needsImage ? tr('Choose a source image first.', 'اول یک تصویر انتخاب کن.') : tr('Enter a prompt first.', 'اول یک پرامپت بنویس.'), true);
      return;
    }
    const working = tr('Creating output…', 'در حال ساخت خروجی…');
    const settings = mode === 'vector' ? { profile: options.value }
      : mode === 'music' ? { seconds: Number(options.value) } : { steps: Number(options.value) };
    const payload: Record<string, unknown> = { model_id: select.value, ...settings };
    if (!needsImage) payload.prompt = prompt.value.trim();
    work(true, working);
    setStatus(mode === 'vector' ? working : `${working} ${api.device()}`);
    let result: Output | undefined;
    try {
      if (needsImage && file) {
        const bytes = new Uint8Array(await file.arrayBuffer());
        let binary = '';
        for (let offset = 0; offset < bytes.length; offset += 16384) {
          binary += String.fromCharCode(...bytes.subarray(offset, offset + 16384));
        }
        payload.image = btoa(binary);
      }
      result = await api.call<Output>('creative_generate', payload);
      const { name } = result;
      history = [result, ...history.filter(item => item.name !== name)].slice(0, 50);
      renderHistory();
      setStatus(tr('Saved to the output folder.', 'در پوشهٔ خروجی ذخیره شد.'));
    } catch (error) { setStatus(String(error), true); }
    finally { work(false); }
    if (result && view.classList.contains('active')) void show(result);
  };
  get<HTMLButtonElement>('creative-folder').onclick = () => {
    if (!api.busy()) void api.call('creative_folder').catch(error => setStatus(String(error), true));
  };
  return {
    refresh,
    progress: ({ processed, total }: { processed: number; total: number }) => {
      if (!installingModel || total <= 0) return;
      progressBar.max = total;
      progressBar.value = processed;
      const percent = new Intl.NumberFormat(api.english() ? 'en-US' : 'fa-IR', { style: 'percent' });
      setStatus(tr(`Downloading model · ${percent.format(processed / total)}`, `در حال دانلود مدل · ${percent.format(processed / total)}`));
    },
    close: clearPreview,
    localize: () => {
      if (api.english() === previousLanguage) return;
      previousLanguage = api.english();
      renderMode();
    },
  };
}
