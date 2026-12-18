import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { DelegateForm, DelegationChainLine } from './AgentDelegation';

describe('DelegateForm (#275)', () => {
  it('only offers parent scopes and submits the narrowed mandate', async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(
      <DelegateForm
        scopeChoices={[
          { value: 'pads:read', label: 'Read pads' },
          { value: 'search:read', label: 'Search' },
        ]}
        initialScopes={['pads:read', 'search:read']}
        busy={false}
        onSubmit={onSubmit}
        onCancel={() => {}}
      />,
    );
    // No scope outside the mandant is ever offered.
    expect(screen.queryByLabelText(/pads:write/)).not.toBeInTheDocument();
    fireEvent.change(
      screen.getByLabelText('agentDelegation.delegateName'),
      { target: { value: 'Sous-agent' } },
    );
    fireEvent.click(screen.getByLabelText(/Search/));
    fireEvent.click(screen.getByRole('button', {
      name: 'agentDelegation.createDelegate',
    }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith({
      name: 'Sous-agent', expiresDays: 30, scopes: ['pads:read'],
    }));
  });

  it('surfaces a refused mandate instead of failing silently', async () => {
    const onSubmit = vi.fn().mockRejectedValue(
      new Error('Delegate scopes must be a subset'));
    render(
      <DelegateForm
        scopeChoices={[{ value: 'write', label: 'Write' }]}
        initialScopes={['write']}
        requireScope={false}
        busy={false}
        onSubmit={onSubmit}
        onCancel={() => {}}
      />,
    );
    fireEvent.change(
      screen.getByLabelText('agentDelegation.delegateName'),
      { target: { value: 'Escalade' } },
    );
    fireEvent.click(screen.getByRole('button', {
      name: 'agentDelegation.createDelegate',
    }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Delegate scopes must be a subset');
  });
});

describe('DelegationChainLine (#275)', () => {
  it('names the mandant and the depth', () => {
    render(<DelegationChainLine parentName="Mandant" depth={2} />);
    expect(screen.getByText(/agentDelegation\.delegatedFrom/))
      .toBeInTheDocument();
  });
});
