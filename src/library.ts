import type { CreativeModel } from './creative-studio';

type Kind = 'image' | 'video' | 'voice' | 'chat' | 'music' | 'vector' | 'mesh';
type Scope = 'find' | 'installed';
const labels: Record<Kind, string> = { image: 'تصویر', video: 'ویدیو', voice: 'صدا', chat: 'چت و کدنویسی',
  music: 'موسیقی', vector: 'SVG', mesh: 'سه‌بعدی' };

function isCreative(kind: Kind) { return kind === 'music' || kind === 'vector' || kind === 'mesh'; }

export function mountLibrary(api: {
  downloads: () => void; busy: () => boolean; view: (view: string) => void; searchImage: () => Promise<void>;
  searchVoice: () => Promise<void>; symbol: (kind: Kind) => string; english: () => boolean;
  creativeCatalog: () => Promise<CreativeModel[]>; downloadCreative: (id: string) => void;
  openCreative: (model: CreativeModel) => void;
  refreshIcons: () => void;
}) {
  const root = document.querySelector<HTMLElement>('#models-view')!;
  root.classList.add('unified-library');
  root.querySelector('h1')!.textContent = 'کتابخانهٔ مدل‌ها';
  root.querySelector('.section-head p')!.remove();
  const oldTabs = root.querySelector<HTMLElement>('.kind-tabs')!; oldTabs.hidden=true;
  const header=document.createElement('div'); header.className='library-header';
  header.innerHTML=`<div class="library-tabs">${(Object.keys(labels) as Kind[]).map(kind=>`<button class="library-tab" data-library-kind="${kind}">${api.symbol(kind)}<span>${labels[kind]}</span></button>`).join('')}</div><div class="library-scopes" role="group" aria-label="نمای مدل‌ها">
    <button type="button" class="small-button" data-library-scope="find">پیداکردن مدل</button>
    <button type="button" class="small-button" data-library-scope="installed">مدل‌های نصب‌شده</button>
  </div><div class="library-search"><input id="library-query" placeholder="نام مدل، خانواده یا زبان را بنویس…"/><button id="library-search-button" class="primary-button" data-work>جست‌وجوی مدل‌ها</button></div><p id="library-source"></p>`;
  oldTabs.after(header);
  const diffusion=root.querySelector<HTMLElement>('.model-layout')!;
  diffusion.firstElementChild!.classList.add('library-installed-pane');
  const voiceSearch=document.querySelector<HTMLElement>('#voice-view .voice-card:last-child')!;
  const voice=document.createElement('div'); voice.className='library-voice-pane';
  const voiceLocal=document.createElement('div');voiceLocal.className='model-card library-voice-local';
  voiceLocal.innerHTML='<div class="card-heading"><h2>مدل‌های صدای نصب‌شده</h2></div>';
  voiceLocal.append(document.querySelector('#installed-voices')!);
  voice.append(voiceLocal,voiceSearch);
  const chat=root.querySelector<HTMLDetailsElement>('.chat-model-manager')!;
  const creative = document.createElement('div');
  creative.className = 'library-creative-grid';
  creative.setAttribute('aria-live', 'polite');
  root.append(voice,chat,creative);
  const downloads = document.createElement('button');
  downloads.type = 'button';
  downloads.className = 'small-button';
  downloads.textContent = 'مرکز دانلود';
  downloads.onclick = api.downloads;
  const controls = document.createElement('div');
  controls.className = 'library-utilities';
  const folders = document.createElement('button');
  folders.type = 'button';
  folders.className = 'small-button library-folders-link';
  folders.textContent = 'پوشه‌ها';
  folders.onclick = () => {
    api.view('settings');
    document.querySelector<HTMLButtonElement>('[data-settings-tab="storage"]')!.click();
  };
  controls.append(downloads, diffusion.querySelector('.library-tools-fold')!, folders);
  header.after(controls);
  const query=document.querySelector<HTMLInputElement>('#library-query')!;
  const source=document.querySelector<HTMLElement>('#library-source')!;
  const chatSource=document.createElement('select');chatSource.id='library-chat-source';chatSource.setAttribute('aria-label','منبع مدل چت');
  chatSource.innerHTML='<option value="huggingface">Hugging Face · GGUF</option><option value="ollama">Ollama</option>';
  header.querySelector('.library-search')!.prepend(chatSource);chatSource.hidden=true;
  const queries:Record<Kind,string>={image:'',video:'',voice:'فارسی',chat:'',music:'',vector:'',mesh:''};
  let current: Kind = 'image';
  let scope: Scope = 'find';
  let catalog: CreativeModel[] = [];
  let catalogRequest = 0;
  const tr = (en: string, fa: string) => api.english() ? en : fa;
  const renderCreative = () => {
    if (!isCreative(current)) return;
    const filter = query.value.trim().toLowerCase();
    const cards = catalog.filter(model => (current === 'mesh' ? model.kind.startsWith('mesh-') : model.kind === current)
      && (scope !== 'installed' || model.ready)
      && [model.name, model.id, model.license].some(value => value.toLowerCase().includes(filter)))
      .sort((a, b) => Number(Boolean(b.external)) - Number(Boolean(a.external)));
    creative.replaceChildren();
    if (!cards.length) {
      creative.textContent = tr('No matching models.', 'مدلی مطابق این جست‌وجو پیدا نشد.');
      return;
    }
    for (const model of cards) {
      const card = document.createElement('article');
      card.className = 'model-card library-creative-card';
      card.innerHTML = `<div class="library-creative-heading">${api.symbol(current)}<h2 dir="auto"></h2></div>
        <p dir="ltr"></p><small></small><div class="library-creative-actions"><button type="button" class="small-button"></button></div>`;
      card.querySelector('h2')!.textContent = model.name;
      card.querySelector('p')!.textContent = model.id;
      const notes = model.license ? [model.license] : [];
      if (model.size_gb) notes.push(`${tr('About', 'حدود')} ${model.size_gb} GB`);
      if (model.feature === 'relief') notes.push(tr('Image to colored depth relief', 'ساخت برجستگی رنگی از تصویر'));
      if (model.feature === 'pixel') notes.push(tr('Built-in · pixel artwork', 'داخلی · تصویر پیکسلی'));
      if (model.external) notes.push(tr('Baidu Linux/NVIDIA runtime', 'محیط اجرای Linux/NVIDIA بایدو'));
      if (model.ready) notes.push(tr('Files installed', 'فایل‌ها نصب شده‌اند'));
      card.querySelector('small')!.textContent = notes.join(' · ');
      const action = card.querySelector<HTMLButtonElement>('button')!;
      action.textContent = model.ready ? tr('Open', 'باز کردن') : tr('Review and download', 'بررسی و دانلود');
      action.onclick = () => {
        if (api.busy()) return;
        if (model.ready) api.openCreative(model);
        else api.downloadCreative(model.id);
      };
      if (model.url) {
        const link = document.createElement('a');
        link.href = model.url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.textContent = model.external ? tr('Run instructions ↗', 'راهنمای اجرا ↗') : tr('Model or engine ↗', 'صفحهٔ مدل یا موتور ↗');
        card.querySelector('.library-creative-actions')!.append(link);
      }
      creative.append(card);
    }
    api.refreshIcons();
  };
  const refreshCreative = async () => {
    if (!isCreative(current)) return;
    const request = ++catalogRequest;
    if (!catalog.length) creative.textContent = tr('Reading installed models…', 'در حال بررسی مدل‌های نصب‌شده…');
    try {
      const results = await api.creativeCatalog();
      if (request !== catalogRequest) return;
      catalog = results;
      renderCreative();
    } catch (error) {
      if (request === catalogRequest && isCreative(current)) creative.textContent = String(error);
    }
  };
  const selectScope = (next: Scope) => {
    scope = next;
    root.dataset.libraryScope = scope;
    root.querySelectorAll<HTMLButtonElement>('[data-library-scope]').forEach(button =>
      button.setAttribute('aria-pressed', String(button.dataset.libraryScope === scope)));
    if (scope === 'installed' && current === 'chat') {
      chat.querySelector<HTMLDetailsElement>('.chat-installed-fold')!.open = true;
      chat.querySelector<HTMLButtonElement>('#chat-refresh')!.click();
    }
    renderCreative();
  };
  root.querySelectorAll<HTMLButtonElement>('[data-library-scope]').forEach(button => {
    button.onclick = () => selectScope(button.dataset.libraryScope as Scope);
  });
  const select=(kind:Kind,sync=true)=>{
    queries[current]=query.value;current=kind;query.value=queries[kind];
    root.dataset.libraryKind=kind;
    chatSource.hidden=kind!=='chat';
    diffusion.hidden=kind!=='image'&&kind!=='video';voice.hidden=kind!=='voice';chat.hidden=kind!=='chat';
    creative.hidden = !isCreative(kind);
    if (isCreative(kind)) { renderCreative(); void refreshCreative(); }
    if (kind === 'chat') {
      chat.open = true;
      if (scope === 'installed') selectScope(scope);
    }
    root.querySelectorAll<HTMLButtonElement>('[data-library-kind]').forEach(button => {
      const selected = button.dataset.libraryKind === kind;
      button.classList.toggle('active', selected);
      button.setAttribute('aria-pressed', String(selected));
    });
    source.textContent=isCreative(kind)?tr('Models and engines for Creative tools', 'مدل‌ها و موتورهای ابزارهای خلاق'):kind==='chat'?'برای مدل‌های GGUF می‌توانی موتور Ollama، llama.cpp CPU یا llama.cpp Vulkan را انتخاب کنی.':kind==='voice'?'Hugging Face · نام مدل یا زبان، مثلاً فارسی یا English':'Hugging Face · مدل کامل، تک‌فایل، LoRA و GGUF';
    if(sync&&(kind==='image'||kind==='video'))root.querySelector<HTMLButtonElement>(`[data-kind="${kind}"]`)!.click();
    if(kind==='voice')document.querySelector<HTMLButtonElement>('#refresh-installed-voices')!.click();
  };
  root.querySelectorAll<HTMLButtonElement>('[data-library-kind]').forEach(button=>button.onclick=()=>select(button.dataset.libraryKind as Kind));
  root.querySelectorAll<HTMLButtonElement>('[data-kind]').forEach(button=>button.addEventListener('click',()=>select(button.dataset.kind as Kind,false)));
  document.querySelector<HTMLButtonElement>('#voice-model-tab')!.onclick=()=>select('voice');
  const search=async()=>{
    if(api.busy())return;
    queries[current]=query.value;
    if(isCreative(current)){renderCreative();return;}
    if(current==='chat'){
      document.dispatchEvent(new CustomEvent('nocturne-chat-search',{detail:{query:query.value.trim(),source:chatSource.value}}));return;
    }
    if(current==='voice'){
      document.querySelector<HTMLInputElement>('#voice-search-input')!.value=query.value;
      await api.searchVoice();
    }else{
      document.querySelector<HTMLInputElement>('#search-input')!.value=query.value;
      await api.searchImage();
    }
  };
  document.querySelector<HTMLButtonElement>('#library-search-button')!.onclick=()=>void search();
  query.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();void search();}};
  query.oninput = () => renderCreative();
  const voiceLink=document.createElement('button');voiceLink.className='small-button';voiceLink.textContent='پیداکردن و دانلود مدل صدا';
  document.querySelector('#voice-view .voice-card')!.prepend(voiceLink);
  voiceLink.onclick=()=>{api.view('models');selectScope('find');select('voice');};
  document.querySelectorAll<HTMLButtonElement>('[data-chat-preset]').forEach(button=>button.addEventListener('click',()=>{chatSource.value='ollama';query.value=button.dataset.chatPreset!;void search();}));
  document.querySelectorAll<HTMLButtonElement>('[data-search-family]').forEach(button=>button.addEventListener('click',()=>{query.value=button.dataset.searchFamily!;}));
  for(const [id,value] of [['persian-voice-search','فارسی'],['popular-voice-search','']])document.getElementById(id)!.addEventListener('click',()=>{query.value=value;});
  const discovery = document.createElement('div');
  discovery.className = 'library-discovery engine-presets';
  for (const name of ['FLUX', 'FLUX.2', 'Uncensored', 'FLUX Uncensored']) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'small-button';
    button.textContent = name;
    button.onclick = () => { selectScope('find'); select('image'); query.value = name; void search(); };
    discovery.append(button);
  }
  header.querySelector('.library-search')!.after(discovery);
  selectScope('find');
  select('image',false);
  return { refreshCreative, renderCreative, showCreative: (kind: 'mesh' | 'vector' | 'music') => {
    selectScope('find');
    select(kind);
  } };
}
