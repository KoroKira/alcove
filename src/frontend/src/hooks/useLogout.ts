import { useMutation, useQueryClient } from '@tanstack/react-query';
import { clearPrivateApiCaches } from '../lib/privateApiCache';
import { api } from '../api/client';

interface LogoutResponse {
  status: string;
  logout_url: string;
}

interface LogoutError extends Error {}

const logoutUser = (): Promise<LogoutResponse> => api.post('/api/auth/logout');

export const useLogout = () => {
  const queryClient = useQueryClient();

  return useMutation<LogoutResponse, LogoutError, void>({
    mutationFn: logoutUser,
    onSuccess: async (data) => {
      console.debug('[alcove] Logout mutation successful, Keycloak URL:', data.logout_url);

      try {
        await clearPrivateApiCaches();
      } catch (error) {
        console.warn('[alcove] Could not clear private offline caches during logout:', error);
      }

      // Invalidate authStatus query to trigger a re-fetch and update UI.
      // This will make useAuthStatus re-evaluate, and isAuthenticated should become false.
      // TODO
      queryClient.invalidateQueries({ queryKey: ['authStatus'] });
      window.location.assign(data.logout_url || '/');
    },
    onError: (error) => {
      console.error('[alcove] Logout mutation failed:', error.message);
    },
  });
};
