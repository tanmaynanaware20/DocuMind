import React, { Suspense, lazy } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { ThemeProvider } from './context/ThemeContext';
import { AuthProvider, useAuth } from './context/AuthContext';
import { ToastProvider } from './context/ToastContext';

// Common Layouts
import { Navbar } from './components/common/Navbar';
import { Footer } from './components/common/Footer';
import { AppLayout } from './components/layout/AppLayout';

function lazyPage<T extends React.ComponentType<object>, K extends string>(
  loader: () => Promise<Record<K, T>>,
  exportName: K
) {
  return lazy(async () => {
    const mod = await loader();
    return { default: mod[exportName] };
  });
}

// Public Pages (route-level code-split)
const LandingPage = lazyPage(() => import('./pages/public/LandingPage'), 'LandingPage');
const FeaturesPage = lazyPage(() => import('./pages/public/FeaturesPage'), 'FeaturesPage');
const SolutionsPage = lazyPage(() => import('./pages/public/SolutionsPage'), 'SolutionsPage');
const PricingPage = lazyPage(() => import('./pages/public/PricingPage'), 'PricingPage');
const SecurityPage = lazyPage(() => import('./pages/public/SecurityPage'), 'SecurityPage');
const PrivacyPage = lazyPage(() => import('./pages/public/PrivacyPage'), 'PrivacyPage');
const TermsPage = lazyPage(() => import('./pages/public/TermsPage'), 'TermsPage');

// Auth Pages (route-level code-split)
const LoginPage = lazyPage(() => import('./pages/auth/LoginPage'), 'LoginPage');
const RegisterPage = lazyPage(() => import('./pages/auth/RegisterPage'), 'RegisterPage');
const ForgotPasswordPage = lazyPage(() => import('./pages/auth/ForgotPasswordPage'), 'ForgotPasswordPage');

// App Pages (route-level code-split)
const DashboardPage = lazyPage(() => import('./pages/app/DashboardPage'), 'DashboardPage');
const DocumentsPage = lazyPage(() => import('./pages/app/DocumentsPage'), 'DocumentsPage');
const CollectionsPage = lazyPage(() => import('./pages/app/CollectionsPage'), 'CollectionsPage');
const ChatPage = lazyPage(() => import('./pages/app/ChatPage'), 'ChatPage');
const ComparePage = lazyPage(() => import('./pages/app/ComparePage'), 'ComparePage');
const SearchPage = lazyPage(() => import('./pages/app/SearchPage'), 'SearchPage');
const ReportsPage = lazyPage(() => import('./pages/app/ReportsPage'), 'ReportsPage');
const ActivityPage = lazyPage(() => import('./pages/app/ActivityPage'), 'ActivityPage');
const SettingsPage = lazyPage(() => import('./pages/app/SettingsPage'), 'SettingsPage');

const RouteFallback: React.FC = () => (
  <div className="min-h-[60vh] flex items-center justify-center bg-slate-50 dark:bg-slate-950">
    <div className="w-8 h-8 rounded-full border-2 border-blue-600 border-t-transparent animate-spin" />
  </div>
);

// Public wrapper layout with Navbar & Footer
const PublicLayout: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  return (
    <div className="flex flex-col min-h-screen">
      <Navbar />
      <main className="flex-1">{children}</main>
      <Footer />
    </div>
  );
};

// Protected route wrapper
const ProtectedRoute: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { isLoading } = useAuth();

  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50 dark:bg-slate-950">
        <div className="w-8 h-8 rounded-full border-2 border-blue-600 border-t-transparent animate-spin" />
      </div>
    );
  }

  return <>{children}</>;
};

export function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <ToastProvider>
          <BrowserRouter>
            <Suspense fallback={<RouteFallback />}>
              <Routes>
            {/* Public Pages */}
            <Route path="/" element={<PublicLayout><LandingPage /></PublicLayout>} />
            <Route path="/features" element={<PublicLayout><FeaturesPage /></PublicLayout>} />
            <Route path="/solutions" element={<PublicLayout><SolutionsPage /></PublicLayout>} />
            <Route path="/pricing" element={<PublicLayout><PricingPage /></PublicLayout>} />
            <Route path="/security" element={<PublicLayout><SecurityPage /></PublicLayout>} />
            <Route path="/privacy" element={<PublicLayout><PrivacyPage /></PublicLayout>} />
            <Route path="/terms" element={<PublicLayout><TermsPage /></PublicLayout>} />

            {/* Auth Screens */}
            <Route path="/login" element={<LoginPage />} />
            <Route path="/register" element={<RegisterPage />} />
            <Route path="/forgot-password" element={<ForgotPasswordPage />} />

            {/* Application Workspace Routes */}
            <Route
              path="/app"
              element={
                <ProtectedRoute>
                  <AppLayout />
                </ProtectedRoute>
              }
            >
              <Route index element={<DashboardPage />} />
              <Route path="documents" element={<DocumentsPage />} />
              <Route path="collections" element={<CollectionsPage />} />
              <Route path="chat" element={<ChatPage />} />
              <Route path="search" element={<SearchPage />} />
              <Route path="compare" element={<ComparePage />} />
              <Route path="reports" element={<ReportsPage />} />
              <Route path="activity" element={<ActivityPage />} />
              <Route path="settings" element={<SettingsPage />} />
            </Route>

            {/* Fallback */}
            <Route path="*" element={<Navigate to="/" replace />} />
              </Routes>
            </Suspense>
          </BrowserRouter>
      </ToastProvider>
    </AuthProvider>
  </ThemeProvider>
  );
}

export default App;
