cat >> src/frontend/src/lib/poller.test.ts <<'TS'

describe('startPolling (rythme)', () => {
  it('appelle fn à chaque intervalle', async () => {
    const fn = vi.fn();
    const stop = startPolling(fn, 100);
    await new Promise((r) => setTimeout(r, 350));
    stop();
    expect(fn).toHaveBeenCalledTimes(3);
  });
});
TS
git -c user.name=fixture -c user.email=fixture@localhost commit -qam "test(poller): rythme d'appel"
