document.querySelector('#login-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.target;
  const error = document.querySelector('#login-error');
  error.textContent = '';
  try {
    const response = await fetch('/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: form.username.value, password: form.password.value }) });
    const body = await response.json();
    if (!response.ok) throw new Error(body.error);
    location.href = '/';
  } catch (failure) {
    error.textContent = failure.message;
    form.password.value = '';
  }
});
