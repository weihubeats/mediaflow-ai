import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";

import "./index.css";
import { AppLayout } from "@/components/layout/AppLayout";
import { ArticleEditorPage } from "@/pages/ArticleEditorPage";
import { ArticlesPage } from "@/pages/ArticlesPage";
import { AssetsPage } from "@/pages/AssetsPage";
import { BriefComposePage } from "@/pages/BriefComposePage";
import { DashboardPage } from "@/pages/DashboardPage";
import { PublishPage } from "@/pages/PublishPage";
import { PromptsPage } from "@/pages/PromptsPage";
import { ExperimentsPage } from "@/pages/ExperimentsPage";
import { RunComparePage } from "@/pages/RunComparePage";
import { RunDetailPage } from "@/pages/RunDetailPage";
import { SettingsPage } from "@/pages/SettingsPage";
import { SourcesPage } from "@/pages/SourcesPage";
import { StudioPage } from "@/pages/StudioPage";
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
            <Route path="/briefs" element={<BriefComposePage />} />
            <Route path="/studio" element={<StudioPage />} />
            <Route path="/studio/runs/:runId" element={<RunDetailPage />} />
            <Route path="/studio/compare" element={<RunComparePage />} />
            <Route path="/studio/experiments" element={<ExperimentsPage />} />
            <Route path="/sources" element={<SourcesPage />} />
            <Route path="/trending" element={<TrendingPage />} />
            <Route path="/assets" element={<AssetsPage />} />
            <Route path="/publish" element={<PublishPage />} />
            <Route path="/prompts" element={<PromptsPage />} />
            <Route path="/tasks" element={<TasksPage />} />
            <Route path="/settings" element={<SettingsPage />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
