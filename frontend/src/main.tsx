import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import './index.css'
import './styles/panel.css'
import App from './App.tsx'
import { FlagUrls } from './contexts/FlagUrls'

const flags = import.meta.glob<string>('/node_modules/flag-icons/flags/4x3/??.svg', {
  eager: true,
  query: '?url&no-inline',
  import: 'default',
});

const flagUrls = Object.fromEntries(Object.entries(flags).map(([path, url]) => [path.split('/').pop()!.replace('.svg', '').toUpperCase(), url]))

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
})

document.documentElement.dataset.theme = localStorage.getItem('theme') === 'light' ? 'light' : 'dark'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <FlagUrls.Provider value={flagUrls}>
        <App />
      </FlagUrls.Provider>
    </QueryClientProvider>
  </StrictMode>,
)
