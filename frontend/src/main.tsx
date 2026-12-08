import React from "react";
import ReactDOM from "react-dom/client";
import { App } from "./App";
import { AnonAnswer } from "./components/AnonAnswer";
import "./styles.css";

// The token-only anonymous answer end is a separate surface from the meeting
// app: it works at /anon even when the meeting cookie session is gone.
const isAnonRoute = window.location.pathname === "/anon" || window.location.pathname.startsWith("/anon/");

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    {isAnonRoute ? <AnonAnswer /> : <App />}
  </React.StrictMode>,
);
