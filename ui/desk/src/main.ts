import { mount } from 'svelte'
import App from './App.svelte'
import './tokens.css'

const target = document.getElementById('app')
if (!target) throw new Error('Desk mount is unavailable')
mount(App, { target })
