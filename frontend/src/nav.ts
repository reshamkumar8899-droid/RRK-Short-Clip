import {
  LayoutDashboard,
  Database,
  Wand2,
  Box,
  Scissors,
  type LucideIcon,
} from "lucide-react";

export const NAV: { to: string; icon: LucideIcon; label: string; ord: string }[] = [
  { to: "/studio", icon: Scissors, label: "clip studio", ord: "00" },
  { to: "/dashboard", icon: LayoutDashboard, label: "clip gallery", ord: "01" },
  { to: "/dashboard/training", icon: Wand2, label: "clip generator", ord: "02" },
  { to: "/dashboard/datasets", icon: Database, label: "clip datasets", ord: "03" },
  { to: "/dashboard/models", icon: Box, label: "model exports", ord: "04" },
];
