// 접근 안내: 공개 사이트가 접근 코드를 요구하면(서버가 401 과 code_required 를 돌려줌, access.js) 화면 전체를 이것으로 바꾼다.
// 기획서의 링크·QR로 들어오면 코드가 주소에 실려 이 화면을 보지 않는다. 코드를 따로 받은 사람은 여기에 적어 들어온다.
// 읽기 전용 데모에서는 띄우지 않는다(app.js).
import { html, useState, useEffect, useRef } from '../lib.js';
import { Icon } from '../ui.js';
import { Logo } from './shell.js';

const WRONG = '접근 코드가 맞지 않습니다. 다시 확인해 주십시오.';

/** reason: 'missing'(코드 없이 들어옴) | 'wrong'(저장해 둔·링크의 코드가 맞지 않음).
 *  onSubmit(code): 들어가면 null, 아니면 'wrong' 또는 보여 줄 문장으로 끝나는 Promise. */
export function AccessGate({ reason, onSubmit }) {
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(reason === 'wrong' ? WRONG : '');
  const input = useRef(null);
  useEffect(() => { input.current?.focus(); }, []);

  const submit = async e => {
    e.preventDefault();
    if (busy) return;
    const value = code.trim();
    if (!value) { setError('접근 코드를 입력해 주십시오.'); input.current?.focus(); return; }
    setBusy(true);
    setError('');
    const fail = await onSubmit(value);
    if (!fail) return;                                   // 들어갔다: 이 화면은 곧 사라진다
    setBusy(false);
    setError(fail === 'wrong' ? WRONG : fail);
    input.current?.select();
  };

  return html`
    <div class="gate">
      <main class="gate-inner">
        <div class="gate-brand"><${Logo} /></div>
        <section class="card gate-card" aria-labelledby="gate-title">
          <span class="gate-icon" aria-hidden="true"><${Icon} name="lock" size=${20} /></span>
          <h1 class="gate-title" id="gate-title">접근 코드가 필요합니다</h1>
          <p class="gate-text"><span>기획서에 있는 링크나 QR로 들어오면 바로 열립니다.</span> <span>코드를 받으셨다면 입력해 주십시오.</span></p>
          <form class="gate-form" onSubmit=${submit} novalidate>
            <label class="label" for="gate-code">접근 코드</label>
            <input id="gate-code" ref=${input} class="input gate-input" type="text" value=${code}
              onInput=${e => { setCode(e.currentTarget.value); if (error) setError(''); }}
              autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" enterkeyhint="go"
              aria-invalid=${error ? 'true' : undefined} aria-describedby=${error ? 'gate-error' : undefined} />
            ${error && html`<p class="gate-error" id="gate-error" role="alert"><${Icon} name="alert" size=${14} />${error}</p>`}
            <button class="btn btn-primary btn-lg gate-submit" type="submit" disabled=${busy} aria-busy=${busy ? 'true' : undefined}>
              ${busy ? '확인하는 중' : html`들어가기<${Icon} name="arrowRight" />`}
            </button>
          </form>
        </section>
        <p class="gate-foot">위탁운용사 정기 점검 에이전트 · SEC EDGAR · IAPD 공개 공시</p>
      </main>
    </div>`;
}
