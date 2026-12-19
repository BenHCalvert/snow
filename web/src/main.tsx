import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import ErrorBoundary from "./components/ErrorBoundary";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary fallback={<div className="empty">Something went wrong showing snow data. Try refreshing the page.</div>}>
      <App />
    </ErrorBoundary>
  </StrictMode>,
);
