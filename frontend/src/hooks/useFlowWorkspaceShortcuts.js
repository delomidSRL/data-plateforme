import { useEffect } from "react";

// Module 21 étape 3 — Alt+←/Alt+→ naviguent l'historique de drill-down de l'onglet actif ;
// Backspace est un raccourci supplémentaire pour "retour" (déjà demandé par le spec), mais c'est
// une touche d'édition de texte très commune — garde de focus obligatoire (décision 14 du plan)
// pour ne jamais intercepter une frappe dans un champ texte/éditeur.
function isTextInputFocused() {
  const el = document.activeElement;
  if (!el) return false;
  if (el.isContentEditable) return true;
  return el.tagName === "INPUT" || el.tagName === "TEXTAREA";
}

export default function useFlowWorkspaceShortcuts({ onBack, onForward, onOpenPalette, enabled = true }) {
  useEffect(() => {
    if (!enabled) return;
    const handleKeyDown = (e) => {
      // Ctrl+K (Cmd+K sur Mac) — convention éditeur/palette universelle, volontairement PAS
      // soumise à la garde de focus texte (elle doit s'ouvrir même en tapant ailleurs).
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); onOpenPalette?.(); return; }
      if (e.altKey && e.key === "ArrowLeft") { e.preventDefault(); onBack?.(); return; }
      if (e.altKey && e.key === "ArrowRight") { e.preventDefault(); onForward?.(); return; }
      if (e.key === "Backspace" && !isTextInputFocused()) { e.preventDefault(); onBack?.(); }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onBack, onForward, onOpenPalette, enabled]);
}
