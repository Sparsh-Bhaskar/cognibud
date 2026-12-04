import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router";
import Layout from "./components/Layout";
import Attention from "./pages/Attention";
import ComingSoon from "./pages/ComingSoon";
import Dashboard from "./pages/Dashboard";
import Productivity from "./pages/Productivity";
import Settings from "./pages/Settings";
import Study from "./pages/Study";
import QuizPage from "./pages/Quiz";
import { LiveProvider } from "./api/live";
import "./index.css";

const queryClient = new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false } } });

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <LiveProvider>
        <BrowserRouter>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Dashboard />} />
            <Route path="study" element={<Study />} />
            <Route path="quiz" element={<QuizPage />} />
            <Route path="attention" element={<Attention />} />
            <Route path="productivity" element={<Productivity />} />
            <Route path="settings" element={<Settings />} />
            <Route path="*" element={<ComingSoon title="Not found" phase="—" items={["This page doesn't exist."]} />} />
          </Route>
        </Routes>
        </BrowserRouter>
      </LiveProvider>
    </QueryClientProvider>
  </StrictMode>,
);
