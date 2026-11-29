import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";

import "./index.css";
import { AppLayout } from "@/components/layout/AppLayout";
import { ArticlesPage } from "@/pages/ArticlesPage";
import { ArticleEditorPage } from "@/pages/ArticleEditorPage";
import { AssetsPage } from "@/pages/AssetsPage";
import { DashboardPage } from "@/pages/DashboardPage";
import { SettingsPage } from "@/pages/SettingsPage";
import { SourcesPage } from "@/pages/SourcesPage";
import { StudioPage } from "@/pages/StudioPage";
import { StylePage } from "@/pages/StylePage";
import { TasksPage } from "@/pages/TasksPage";
import { TrendingPage } from "@/pages/TrendingPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
      staleTime: 5_000,
    },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route element={<AppLayout />}>
            <Route index element={<DashboardPage />} />
            <Route path="/articles" element={<ArticlesPage />} />
            <Route path="/articles/:id" element={<ArticleEditorPage />} />
            <Route path="/assets" element={<AssetsPage />} />
            <Route path="/sources" element={<SourcesPage />} />
            <Route path="/studio" element={<StudioPage />} />
            <Route path="/style" element={<StylePage />} />
            <Route path="/trending" element={<TrendingPage />} />
            <Route path="/tasks" element={<TasksPage />} />
            <Route path="/settings" element={<SettingsPage />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
