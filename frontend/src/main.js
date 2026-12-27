import { createApp, h } from 'vue'
import App from './App.vue'
import { icons } from './common'
import './traces.css'
import './style.css'
import './requests.css'
const app = createApp(App)
app.component('Ico', ({ name }) =>
  h('svg', { viewBox: '0 0 24 24', 'aria-hidden': true, class: 'ico' }, [h('path', { d: icons[name] })]),
)
app.mount('#app')
