import type { CapacitorConfig } from "@capacitor/cli";

const config: CapacitorConfig = {
  appId: "com.rrkclips.app",
  appName: "RRK Clips",
  webDir: "dist",
  backgroundColor: "#0b0d12",
  plugins: { SystemBars: { style: "DARK" } },
};

export default config;
