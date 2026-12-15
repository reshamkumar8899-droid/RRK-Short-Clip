import { motion } from "framer-motion";
import { Loader2 } from "lucide-react";
import type { ReactNode, MouseEventHandler } from "react";

interface Props {
  children: ReactNode;
  onClick?: MouseEventHandler<HTMLButtonElement>;
  loading?: boolean;
  className?: string;
  variant?: "primary" | "secondary" | "danger";
  type?: "button" | "submit";
  disabled?: boolean;
}

const variants = {
  primary: "btn-primary",
  secondary: "btn-ghost",
  danger: "btn-danger",
};

export default function AnimatedButton({
  children,
  onClick,
  loading = false,
  className = "",
  variant = "primary",
  type = "button",
  disabled = false,
}: Props) {
  return (
    <motion.button
      type={type}
      onClick={onClick}
      disabled={loading || disabled}
      className={`relative inline-flex items-center justify-center gap-2 rounded-full px-6 py-3 text-sm font-medium lowercase transition-all disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer ${variants[variant]} ${className}`}
    >
      {loading && <Loader2 className="h-4 w-4 animate-spin" />}
      {children}
    </motion.button>
  );
}
