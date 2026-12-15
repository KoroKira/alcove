import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ToastProvider, useToast } from './Toast';

function Harness() {
  const { toast } = useToast();
  return (
    <>
      <button onClick={() => toast({ message: 'Pad enregistré' })}>info</button>
      <button onClick={() => toast({ message: 'Échec', tone: 'error' })}>error</button>
    </>
  );
}

// Issue #33: toasts must be announced exactly once — role=status/alert on
// the toast itself, no extra aria-live wrapper double-announcing.
describe('Toast accessibility', () => {
  it('announces info via status and errors via alert, without a nested live region', async () => {
    const user = userEvent.setup();
    const { container } = render(
      <ToastProvider>
        <Harness />
      </ToastProvider>,
    );
    await user.click(screen.getByRole('button', { name: 'info' }));
    expect(screen.getByRole('status')).toHaveTextContent('Pad enregistré');
    await user.click(screen.getByRole('button', { name: 'error' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Échec');
    expect(container.querySelector('.ap-toasts')).not.toHaveAttribute('aria-live');
    expect(screen.getAllByRole('button', { name: 'common.closeNotification' })).toHaveLength(2);
  });
});
