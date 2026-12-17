import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import { Toaster } from '@/components/ui/sonner'
import { StreamProvider } from '@/providers/stream'
import { App } from './app'
import './index.css'

const queryClient = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } })

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <StreamProvider>
        <BrowserRouter>
          <App />
        </BrowserRouter>
        <Toaster richColors />
      </StreamProvider>
    </QueryClientProvider>
  </StrictMode>,
)
