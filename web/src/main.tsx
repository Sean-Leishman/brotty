import { createRoot } from "react-dom/client";
import "./app.css";
import { App } from "./App";
import { start } from "./store";

createRoot(document.getElementById("root")!).render(<App />);
start();
