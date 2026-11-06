import { mount } from 'svelte';
import App from './App.svelte';
import { preventGestureZoom, trackScreenHeight } from './lib/screen';
import './app.css';

trackScreenHeight(window, document);
preventGestureZoom(document);

mount(App, { target: document.getElementById('app')! });
