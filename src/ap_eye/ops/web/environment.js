function showOpsNotice(message, key, id) {
  try { if (sessionStorage.getItem(key) === 'dismissed') return; } catch (_) { /* Storage may be disabled. */ }
  const notice = document.createElement('aside');
  if (id) notice.id = id;
  notice.className = 'test-environment';
  notice.setAttribute('role', 'note');
  const text = document.createElement('span');
  text.textContent = message;
  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'notice-close';
  close.setAttribute('aria-label', '안내 닫기');
  close.title = '닫기';
  close.textContent = '×';
  close.addEventListener('click', () => {
    try { sessionStorage.setItem(key, 'dismissed'); } catch (_) { /* Dismiss this page even without storage. */ }
    notice.remove();
  });
  notice.append(text, close);
  document.body.prepend(notice);
}

window.opsEnvironmentReady = fetch('/api/environment').then(async (response) => {
  if (!response.ok) throw new Error('실행 환경을 확인할 수 없습니다');
  const environment = await response.json();
  window.opsTestMode = environment.kind === 'test';
  if (window.opsTestMode) {
    showOpsNotice(`${environment.source} 테스트 환경 · 별도 DB의 시험 요청·검사 결과입니다. 운영 트래픽과 탐지 성능 수치가 아닙니다.`,
      `ap-eye.notice.test:${environment.source}`, 'test-environment');
  }
  return environment;
});
// Report failure without claiming that the source is a production environment.
window.opsEnvironmentReady.catch(() => {
  showOpsNotice('실행 환경 확인 실패. 새로고침해 주세요.', 'ap-eye.notice.environment-error');
});
