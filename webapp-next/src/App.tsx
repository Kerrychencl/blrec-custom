import { HashRouter, Navigate, Route, Routes } from 'react-router-dom';
import { Layout } from './components/Layout';
import { LiveMonitorProvider } from './context/LiveMonitorContext';
import { ThemeProvider } from './context/ThemeContext';
import { ToastProvider } from './context/ToastContext';
import { AboutPage } from './pages/AboutPage';
import { HistoryPage } from './pages/HistoryPage';
import { InspectorPage } from './pages/InspectorPage';
import { LogsPage } from './pages/LogsPage';
import { SettingsPage } from './pages/SettingsPage';
import { StreamerHistoryPage } from './pages/StreamerHistoryPage';
import { TaskDetailPage } from './pages/TaskDetailPage';
import { TasksPage } from './pages/TasksPage';

export function App() {
  return (
    <ThemeProvider>
      <ToastProvider>
        <LiveMonitorProvider>
          <HashRouter>
            <Routes>
              <Route element={<Layout />}>
                <Route path="/tasks" element={<TasksPage />} />
                <Route path="/tasks/:roomId" element={<TaskDetailPage />} />
                <Route path="/history" element={<HistoryPage />} />
                <Route path="/history/streamer/:roomId" element={<StreamerHistoryPage />} />
                <Route path="/inspector" element={<InspectorPage />} />
                <Route path="/logs" element={<LogsPage />} />
                <Route path="/settings" element={<SettingsPage />} />
                <Route path="/about" element={<AboutPage />} />
                <Route path="/" element={<Navigate to="/tasks" replace />} />
                <Route path="*" element={<Navigate to="/tasks" replace />} />
              </Route>
            </Routes>
          </HashRouter>
        </LiveMonitorProvider>
      </ToastProvider>
    </ThemeProvider>
  );
}
