import { render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import App from './App';

test('renders Quorum Customer Support Portal sign-in view cleanly when unauthenticated', () => {
  window.sessionStorage.clear();
  render(<App />);
  expect(screen.getByText(/Quorum Customer Support/i)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Sign in/i })).toBeInTheDocument();
});
