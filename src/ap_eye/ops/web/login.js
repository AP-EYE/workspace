try {
  const scheme = localStorage.getItem('ap-eye-color-scheme');
  if (['light','dark'].includes(scheme)) document.querySelector('meta[name="color-scheme"]').content = scheme;
} catch { /* Use the system theme when storage is disabled. */ }

document.querySelector('#login-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.target;
  const error = document.querySelector('#login-error');
  const progress = document.querySelector('#login-progress');
  const button = form.querySelector('button[type="submit"]');
  if (button.disabled) return;
  error.textContent = '';
  form.password.removeAttribute('aria-invalid');
  button.disabled = true;
  button.textContent = '로그인 중';
  progress.textContent = '로그인 확인 중';
  form.setAttribute('aria-busy', 'true');
  try {
    const response = await fetch('/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: form.username.value, password: form.password.value }) });
    const body = await response.json();
    if (!response.ok) {
      if (response.status === 401) form.password.setAttribute('aria-invalid', 'true');
      throw new Error(body.error);
    }
    location.href = '/';
  } catch (failure) {
    error.textContent = failure.message;
    form.password.value = '';
    button.disabled = false;
    button.textContent = '로그인';
    progress.textContent = '';
    form.removeAttribute('aria-busy');
    form.password.focus();
  }
});
