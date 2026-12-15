import { LayoutDashboard, Scissors, type LucideIcon } from "lucide-react";

export const NAV: { to: string; icon: LucideIcon; label: string; ord: string }[] = [
  { to: "/studio", icon: Scissors, label: "clip studio", ord: "00" },
  { to: "/dashboard", icon: LayoutDashboard, label: "clip gallery", ord: "01" },
];
