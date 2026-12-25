/** Change the product name here; nothing else hard-codes it. */
export const APP_NAME = "Adobe Polaris";
export const ASSISTANT_NAME = "Polaris";

/** "Now" for every screen: the real clock (the name is kept so existing screens need no change). */
export const DEMO_NOW = new Date();

export const ROUTES = {
  login: "/login",
  signup: "/signup",
  onboarding: "/onboarding",
  /** The screens after sign up, in order. */
  onboard: {
    welcome: "/onboarding",
    aim: "/onboarding/aim",
    academics: "/onboarding/academics",
    about: "/onboarding/about",
    goal: "/onboarding/goal",
    goalMap: "/onboarding/goal/map",
    /** This semester's courses: asked only when the semester is under way past its registration days. */
    courses: "/onboarding/courses",
    /** Shown once the plan is built: the account has its student by then. */
    roadmap: "/onboarding/roadmap",
  },
  dashboard: "/dashboard",
  addGoal: "/goals/new",
  rateTopics: "/goals/rate",
  profile: "/profile",
  settings: "/settings",
  roadmap: "/roadmap",
  timeline: "/timeline",
  schedule: "/schedule",
  workbook: "/workbook",
  progress: "/progress",
  quiz: (id: string) => `/quiz/${id}`,
  course: (code: string) => `/course/${code}`,
} as const;
