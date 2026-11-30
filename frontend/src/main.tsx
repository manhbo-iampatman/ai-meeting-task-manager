import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { registerUnauthorizedHandler } from './api/client'
import './index.css'
import App from './App.tsx'

// QueryClient: bộ nhớ đệm (cache) dữ liệu lấy từ API, dùng chung toàn ứng dụng.
export const queryClient = new QueryClient()

registerUnauthorizedHandler(() => {
  void queryClient.cancelQueries()
  queryClient.clear()
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
)
