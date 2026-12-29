import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter, RouterProvider } from 'react-router'
import { ErrorBoundary } from '@/components/error-boundary'
import { Toaster } from '@/components/ui/sonner'
import { StreamProvider } from '@/providers/stream'
import { App } from './app'
import './index.css'

// 화면 목록은 app.tsx 의 Routes 가 정한다. 떠나기 전에 묻는 기능(useBlocker)은 이렇게 만든 라우터에서만 된다
const router = createBrowserRouter([{ path: '*', element: <ErrorBoundary><App /></ErrorBoundary> }])
const queryClient = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } })

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <StreamProvider>
        <RouterProvider router={router} />
        <Toaster richColors />
      </StreamProvider>
    </QueryClientProvider>
  </StrictMode>,
)
